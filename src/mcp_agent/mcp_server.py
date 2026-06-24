"""MCP Server module — FastMCP-based server exposing trading bot tools.

Exposes tools via MCP protocol: get_market_status, get_portfolio_snapshot,
get_active_signals, execute_manual_trade, adjust_strategy_params, get_trade_history.

Includes middleware for authentication, rate limiting, logging, and ERC-8004 identity.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from .models import PolicyCheckResult, SpendingPolicy

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Response Models (MCP tool return types)
# ---------------------------------------------------------------------------


class MarketStatus(BaseModel):
    """Current market data returned by get_market_status."""

    price_usdc: float
    rsi: float
    trend_regime: str
    atr: float
    volume_24h: float
    timestamp: int  # UTC epoch seconds


class PortfolioSnapshot(BaseModel):
    """Portfolio state returned by get_portfolio_snapshot."""

    eth_balance: float
    usdc_balance: float
    total_value_usdc: float
    allocation: dict[str, float]  # strategy -> percentage
    last_updated: int


class SignalInfo(BaseModel):
    """Active signal info returned by get_active_signals."""

    action: str
    confidence: float
    source_agent: str
    asset_pair: str
    timestamp: int


class TradeResult(BaseModel):
    """Result of a manual trade execution."""

    success: bool
    tx_hash: str = ""
    amount_executed: float = 0.0
    error: str = ""


class AdjustResult(BaseModel):
    """Result of strategy parameter adjustment."""

    success: bool
    applied_params: dict[str, Any] = {}
    error: str = ""


class TradeRecord(BaseModel):
    """Historical trade record."""

    timestamp: int
    direction: str
    amount: float
    pair: str
    price: float
    tx_hash: str
    status: str


# ---------------------------------------------------------------------------
# Structured Error Response
# ---------------------------------------------------------------------------


class MCPError(BaseModel):
    """Structured error response for MCP tool failures."""

    error: bool = True
    code: str
    message: str
    details: dict[str, Any] = {}


# ---------------------------------------------------------------------------
# Auth Middleware — API key validation (32-128 chars)
# ---------------------------------------------------------------------------


def validate_api_key(api_key: str | None) -> MCPError | None:
    """Validate an API key. Returns None if valid, MCPError if invalid.

    A valid API key is a non-empty string with length between 32 and 128
    characters (inclusive). All other strings are rejected.
    Does not reveal whether a key exists in any store.
    """
    if api_key is None or not isinstance(api_key, str):
        return MCPError(
            code="AUTH_INVALID_KEY",
            message="Invalid API key provided.",
            details={"reason": "missing_or_invalid"},
        )
    if len(api_key) < 32 or len(api_key) > 128:
        return MCPError(
            code="AUTH_INVALID_KEY",
            message="Invalid API key provided.",
            details={"reason": "invalid_credentials"},
        )
    return None



# ---------------------------------------------------------------------------
# Rate Limit Middleware — 60 req/min sliding window per client
# ---------------------------------------------------------------------------


@dataclass
class RateLimiter:
    """Sliding window rate limiter.

    Tracks request timestamps per client and enforces a maximum number of
    requests within a sliding window.
    """

    max_requests: int = 60
    window_seconds: float = 60.0
    _requests: dict[str, list[float]] = field(default_factory=dict)

    def _prune(self, client_id: str, now: float) -> None:
        """Remove timestamps older than the window."""
        if client_id not in self._requests:
            return
        cutoff = now - self.window_seconds
        self._requests[client_id] = [
            ts for ts in self._requests[client_id] if ts > cutoff
        ]

    def check(self, client_id: str, now: float | None = None) -> MCPError | None:
        """Check if a request is allowed. Returns None if allowed, MCPError if rate limited.

        If rejected, the error includes seconds_until_reset — the number of
        seconds until the oldest request in the window expires.
        """
        if now is None:
            now = time.time()

        self._prune(client_id, now)

        timestamps = self._requests.get(client_id, [])
        if len(timestamps) >= self.max_requests:
            # Calculate seconds until the oldest request expires
            oldest = min(timestamps)
            seconds_until_reset = max(0.0, (oldest + self.window_seconds) - now)
            return MCPError(
                code="RATE_LIMIT_EXCEEDED",
                message="Rate limit exceeded. Please retry later.",
                details={
                    "retry_after_seconds": round(seconds_until_reset, 1),
                    "limit": self.max_requests,
                    "window_seconds": self.window_seconds,
                },
            )
        return None

    def record(self, client_id: str, now: float | None = None) -> None:
        """Record a request timestamp for the client."""
        if now is None:
            now = time.time()
        if client_id not in self._requests:
            self._requests[client_id] = []
        self._requests[client_id].append(now)

    def allow(self, client_id: str, now: float | None = None) -> MCPError | None:
        """Check and record a request in one call. Returns None if allowed."""
        if now is None:
            now = time.time()
        error = self.check(client_id, now)
        if error is not None:
            return error
        self.record(client_id, now)
        return None



# ---------------------------------------------------------------------------
# Logging Middleware — tool invocation logging
# ---------------------------------------------------------------------------


@dataclass
class InvocationLog:
    """Record of a single tool invocation."""

    tool_name: str
    caller_id: str
    params: str  # truncated to 1024 chars
    response_time_ms: float
    status: str  # "success" or "failure"
    timestamp: float


class LoggingMiddleware:
    """Logs all MCP tool invocations with truncated params."""

    MAX_PARAM_LENGTH = 1024

    def __init__(self) -> None:
        self._logs: list[InvocationLog] = []

    def log_invocation(
        self,
        tool_name: str,
        caller_id: str,
        params: str,
        response_time_ms: float,
        status: str,
    ) -> InvocationLog:
        """Record a tool invocation. Params are truncated to 1024 chars."""
        truncated_params = params[: self.MAX_PARAM_LENGTH]
        entry = InvocationLog(
            tool_name=tool_name,
            caller_id=caller_id,
            params=truncated_params,
            response_time_ms=response_time_ms,
            status=status,
            timestamp=time.time(),
        )
        self._logs.append(entry)
        logger.info(
            "MCP invocation: tool=%s caller=%s time=%.1fms status=%s",
            tool_name,
            caller_id,
            response_time_ms,
            status,
        )
        return entry

    @property
    def logs(self) -> list[InvocationLog]:
        """Return all recorded invocation logs."""
        return list(self._logs)



# ---------------------------------------------------------------------------
# ERC-8004 Middleware — agent identity verification (optional)
# ---------------------------------------------------------------------------


class ERC8004Middleware:
    """Verifies ERC-8004 agent identity from request headers.

    This middleware is optional — if no identity headers are present, the
    request is allowed through (falls back to API key auth only).
    When headers ARE present, they must be valid.
    """

    HEADER_ADDRESS = "X-Agent-Address"
    HEADER_SIGNATURE = "X-Agent-Signature"

    def __init__(self, verify_func: Any | None = None) -> None:
        """Initialize with an optional verification function.

        verify_func should be: async (address: str, signature: bytes, payload: bytes) -> bool
        If None, ERC-8004 verification is disabled (degraded mode).
        """
        self._verify_func = verify_func

    async def verify_identity(
        self, headers: dict[str, str], payload: bytes
    ) -> MCPError | None:
        """Verify ERC-8004 identity from request headers.

        Returns None if identity is valid or headers are absent (optional).
        Returns MCPError if headers are present but invalid.
        """
        address = headers.get(self.HEADER_ADDRESS)
        signature = headers.get(self.HEADER_SIGNATURE)

        # If no identity headers, skip (optional middleware)
        if not address and not signature:
            return None

        # If partial headers, reject
        if not address or not signature:
            return MCPError(
                code="ERC8004_INCOMPLETE",
                message="Incomplete ERC-8004 identity headers.",
                details={"reason": "both address and signature headers required"},
            )

        # If no verify function configured, operate in degraded mode
        if self._verify_func is None:
            logger.warning(
                "ERC-8004 verification not configured; allowing request in degraded mode."
            )
            return None

        try:
            sig_bytes = bytes.fromhex(signature.removeprefix("0x"))
            is_valid = await self._verify_func(address, sig_bytes, payload)
            if not is_valid:
                return MCPError(
                    code="ERC8004_INVALID",
                    message="ERC-8004 identity verification failed.",
                    details={"reason": "signature_mismatch"},
                )
        except Exception as exc:
            logger.error("ERC-8004 verification error: %s", exc)
            return MCPError(
                code="ERC8004_INVALID",
                message="ERC-8004 identity verification failed.",
                details={"reason": "verification_error"},
            )

        return None



# ---------------------------------------------------------------------------
# Strategy Parameter Bounds Validation
# ---------------------------------------------------------------------------

# Default parameter bounds for adjust_strategy_params
DEFAULT_PARAM_BOUNDS: dict[str, tuple[float, float]] = {
    "rsi_oversold": (10.0, 40.0),
    "rsi_overbought": (60.0, 90.0),
    "swing_threshold_pct": (0.5, 10.0),
    "scalp_threshold_pct": (0.1, 5.0),
    "confidence_threshold": (0.0, 1.0),
    "max_position_pct": (1.0, 100.0),
    "stop_loss_pct": (0.5, 20.0),
    "take_profit_pct": (0.5, 50.0),
    "atr_multiplier": (0.5, 5.0),
    "volume_threshold": (0.0, 1000000.0),
}


def validate_strategy_params(
    params: dict[str, Any],
    bounds: dict[str, tuple[float, float]] | None = None,
) -> MCPError | None:
    """Validate strategy parameters against configured bounds.

    Returns None if all params are valid, MCPError identifying the first
    invalid parameter and its valid range.
    """
    if bounds is None:
        bounds = DEFAULT_PARAM_BOUNDS

    for param_name, value in params.items():
        if param_name not in bounds:
            return MCPError(
                code="PARAM_UNKNOWN",
                message=f"Unknown parameter: {param_name}",
                details={
                    "parameter": param_name,
                    "known_parameters": list(bounds.keys()),
                },
            )
        if not isinstance(value, (int, float)):
            return MCPError(
                code="PARAM_INVALID_TYPE",
                message=f"Parameter '{param_name}' must be numeric.",
                details={"parameter": param_name, "received_type": type(value).__name__},
            )
        min_val, max_val = bounds[param_name]
        if value < min_val or value > max_val:
            return MCPError(
                code="PARAM_OUT_OF_BOUNDS",
                message=f"Parameter '{param_name}' value {value} is outside valid range [{min_val}, {max_val}].",
                details={
                    "parameter": param_name,
                    "value": value,
                    "min": min_val,
                    "max": max_val,
                },
            )

    return None



# ---------------------------------------------------------------------------
# Spending Policy Validation for execute_manual_trade
# ---------------------------------------------------------------------------


def validate_trade_against_policy(
    amount: float, policy: SpendingPolicy
) -> MCPError | None:
    """Validate a trade amount against the active spending policy.

    Returns None if the trade is allowed, MCPError identifying the violated
    constraint if not.
    """
    # Check per-transaction limit
    if amount > policy.max_per_transaction_usdc:
        return MCPError(
            code="POLICY_VIOLATION",
            message="Trade amount exceeds per-transaction spending limit.",
            details={
                "violated_constraint": "per_transaction",
                "amount": amount,
                "limit": policy.max_per_transaction_usdc,
            },
        )

    # Check daily limit
    remaining_daily = policy.max_daily_usdc - policy.daily_spent_usdc
    if amount > remaining_daily:
        return MCPError(
            code="POLICY_VIOLATION",
            message="Trade amount would exceed daily spending limit.",
            details={
                "violated_constraint": "daily_limit",
                "amount": amount,
                "daily_spent": policy.daily_spent_usdc,
                "daily_limit": policy.max_daily_usdc,
                "remaining": remaining_daily,
            },
        )

    return None



# ---------------------------------------------------------------------------
# MCP Server — FastMCP tool registration and request handling
# ---------------------------------------------------------------------------


class MCPServerApp:
    """MCP Server application wrapping FastMCP with middleware stack.

    Provides the 6 required tools and applies auth, rate limiting, logging,
    and ERC-8004 middleware to all incoming requests.
    """

    VALID_DIRECTIONS = ("buy", "sell")
    VALID_PAIRS = ("ETH/USDC", "USDC/ETH")

    def __init__(
        self,
        spending_policy: SpendingPolicy | None = None,
        param_bounds: dict[str, tuple[float, float]] | None = None,
        market_data_provider: Any | None = None,
        portfolio_provider: Any | None = None,
        signal_provider: Any | None = None,
        trade_executor: Any | None = None,
        trade_history_provider: Any | None = None,
        erc8004_verify_func: Any | None = None,
    ) -> None:
        self._spending_policy = spending_policy or SpendingPolicy()
        self._param_bounds = param_bounds or DEFAULT_PARAM_BOUNDS
        self._market_data_provider = market_data_provider
        self._portfolio_provider = portfolio_provider
        self._signal_provider = signal_provider
        self._trade_executor = trade_executor
        self._trade_history_provider = trade_history_provider

        # Middleware instances
        self.rate_limiter = RateLimiter(max_requests=60, window_seconds=60.0)
        self.logging_middleware = LoggingMiddleware()
        self.erc8004_middleware = ERC8004Middleware(verify_func=erc8004_verify_func)

        # Strategy params (mutable, adjusted via adjust_strategy_params)
        self._strategy_params: dict[str, float] = {}

        # Market data cache
        self._market_cache: MarketStatus | None = None
        self._market_cache_ts: float = 0.0

        # FastMCP instance (created lazily)
        self._mcp: Any = None

    def _get_mcp(self) -> Any:
        """Lazily create the FastMCP instance and register tools."""
        if self._mcp is not None:
            return self._mcp

        try:
            from fastmcp import FastMCP
        except ImportError:
            raise RuntimeError(
                "fastmcp is not installed. Install with: pip install fastmcp>=2.0.0"
            )

        self._mcp = FastMCP("eth-usdc-trading-bot")
        self._register_tools()
        return self._mcp

    @property
    def mcp(self) -> Any:
        """Access the underlying FastMCP instance."""
        return self._get_mcp()

    def _register_tools(self) -> None:
        """Register all 6 MCP tools on the FastMCP instance."""
        mcp = self._mcp

        @mcp.tool()
        async def get_market_status() -> dict:
            """Get current ETH/USDC market status (price, RSI, trend, ATR, volume)."""
            return (await self.handle_get_market_status()).model_dump()

        @mcp.tool()
        async def get_portfolio_snapshot() -> dict:
            """Get current portfolio snapshot (balances, allocations)."""
            return (await self.handle_get_portfolio_snapshot()).model_dump()

        @mcp.tool()
        async def get_active_signals() -> list[dict]:
            """Get currently active trading signals."""
            signals = await self.handle_get_active_signals()
            return [s.model_dump() for s in signals]

        @mcp.tool()
        async def execute_manual_trade(direction: str, amount: float, pair: str) -> dict:
            """Execute a manual trade (validates against spending policy)."""
            result = await self.handle_execute_manual_trade(direction, amount, pair)
            return result.model_dump() if isinstance(result, (TradeResult, MCPError)) else result.model_dump()

        @mcp.tool()
        async def adjust_strategy_params(params: dict) -> dict:
            """Adjust strategy parameters (validates against configured bounds)."""
            result = await self.handle_adjust_strategy_params(params)
            return result.model_dump()

        @mcp.tool()
        async def get_trade_history(limit: int = 50) -> list[dict]:
            """Get trade history (most recent trades, default limit 50)."""
            records = await self.handle_get_trade_history(limit)
            return [r.model_dump() for r in records]

    # ------------------------------------------------------------------
    # Middleware pipeline
    # ------------------------------------------------------------------

    def apply_auth(self, api_key: str | None) -> MCPError | None:
        """Apply authentication middleware."""
        return validate_api_key(api_key)

    def apply_rate_limit(self, client_id: str, now: float | None = None) -> MCPError | None:
        """Apply rate limiting middleware."""
        return self.rate_limiter.allow(client_id, now)

    async def apply_erc8004(
        self, headers: dict[str, str], payload: bytes
    ) -> MCPError | None:
        """Apply ERC-8004 identity verification middleware."""
        return await self.erc8004_middleware.verify_identity(headers, payload)

    def process_request(
        self,
        api_key: str | None,
        client_id: str,
        now: float | None = None,
    ) -> MCPError | None:
        """Run auth + rate limit middleware. Returns first error or None."""
        auth_error = self.apply_auth(api_key)
        if auth_error is not None:
            return auth_error

        rate_error = self.apply_rate_limit(client_id, now)
        if rate_error is not None:
            return rate_error

        return None


    # ------------------------------------------------------------------
    # Tool handlers
    # ------------------------------------------------------------------

    async def handle_get_market_status(self) -> MarketStatus | MCPError:
        """Handle get_market_status tool call.

        Returns market data no older than 60 seconds. Uses cache if fresh,
        otherwise fetches from provider.
        """
        now = time.time()

        # Check cache freshness (60 second max age)
        if self._market_cache is not None and (now - self._market_cache_ts) <= 60.0:
            return self._market_cache

        # Fetch fresh data from provider
        if self._market_data_provider is None:
            return MCPError(
                code="SERVICE_UNAVAILABLE",
                message="Market data provider not configured.",
                details={},
            )

        try:
            data = await self._market_data_provider()
            if isinstance(data, MarketStatus):
                self._market_cache = data
                self._market_cache_ts = now
                return data
            # If provider returns a dict, wrap it
            status = MarketStatus(**data)
            self._market_cache = status
            self._market_cache_ts = now
            return status
        except Exception as exc:
            logger.error("Failed to fetch market data: %s", exc)
            return MCPError(
                code="INTERNAL_ERROR",
                message="Failed to fetch market data.",
                details={"error": str(exc)},
            )

    async def handle_get_portfolio_snapshot(self) -> PortfolioSnapshot | MCPError:
        """Handle get_portfolio_snapshot tool call."""
        if self._portfolio_provider is None:
            return MCPError(
                code="SERVICE_UNAVAILABLE",
                message="Portfolio provider not configured.",
                details={},
            )
        try:
            data = await self._portfolio_provider()
            if isinstance(data, PortfolioSnapshot):
                return data
            return PortfolioSnapshot(**data)
        except Exception as exc:
            logger.error("Failed to fetch portfolio: %s", exc)
            return MCPError(
                code="INTERNAL_ERROR",
                message="Failed to fetch portfolio snapshot.",
                details={"error": str(exc)},
            )

    async def handle_get_active_signals(self) -> list[SignalInfo] | MCPError:
        """Handle get_active_signals tool call."""
        if self._signal_provider is None:
            return []
        try:
            data = await self._signal_provider()
            if isinstance(data, list):
                return [
                    s if isinstance(s, SignalInfo) else SignalInfo(**s) for s in data
                ]
            return []
        except Exception as exc:
            logger.error("Failed to fetch signals: %s", exc)
            return MCPError(
                code="INTERNAL_ERROR",
                message="Failed to fetch active signals.",
                details={"error": str(exc)},
            )

    async def handle_execute_manual_trade(
        self, direction: str, amount: float, pair: str
    ) -> TradeResult | MCPError:
        """Handle execute_manual_trade tool call.

        Validates request parameters and spending policy before forwarding.
        """
        # Validate direction
        if direction not in self.VALID_DIRECTIONS:
            return MCPError(
                code="MALFORMED_REQUEST",
                message=f"Invalid trade direction: '{direction}'. Must be one of {self.VALID_DIRECTIONS}.",
                details={"field": "direction", "value": direction},
            )

        # Validate amount
        if not isinstance(amount, (int, float)) or amount <= 0:
            return MCPError(
                code="MALFORMED_REQUEST",
                message="Trade amount must be a positive number.",
                details={"field": "amount", "value": amount},
            )

        # Validate pair
        if pair not in self.VALID_PAIRS:
            return MCPError(
                code="MALFORMED_REQUEST",
                message=f"Invalid trading pair: '{pair}'. Must be one of {self.VALID_PAIRS}.",
                details={"field": "pair", "value": pair},
            )

        # Validate against spending policy
        policy_error = validate_trade_against_policy(amount, self._spending_policy)
        if policy_error is not None:
            return policy_error

        # Forward to trade executor
        if self._trade_executor is None:
            return MCPError(
                code="SERVICE_UNAVAILABLE",
                message="Trade executor not configured.",
                details={},
            )

        try:
            result = await self._trade_executor(direction, amount, pair)
            if isinstance(result, TradeResult):
                return result
            return TradeResult(**result)
        except Exception as exc:
            logger.error("Trade execution failed: %s", exc)
            return TradeResult(success=False, error=str(exc))

    async def handle_adjust_strategy_params(
        self, params: dict[str, Any]
    ) -> AdjustResult | MCPError:
        """Handle adjust_strategy_params tool call.

        Validates each parameter value against configured bounds before applying.
        """
        if not params:
            return MCPError(
                code="MALFORMED_REQUEST",
                message="No parameters provided.",
                details={"field": "params"},
            )

        # Validate all params against bounds
        validation_error = validate_strategy_params(params, self._param_bounds)
        if validation_error is not None:
            return validation_error

        # Apply validated params
        self._strategy_params.update(params)
        return AdjustResult(success=True, applied_params=dict(params))

    async def handle_get_trade_history(self, limit: int = 50) -> list[TradeRecord] | MCPError:
        """Handle get_trade_history tool call."""
        if limit < 1:
            return MCPError(
                code="MALFORMED_REQUEST",
                message="Limit must be a positive integer.",
                details={"field": "limit", "value": limit},
            )

        if self._trade_history_provider is None:
            return []

        try:
            data = await self._trade_history_provider(limit)
            if isinstance(data, list):
                return [
                    r if isinstance(r, TradeRecord) else TradeRecord(**r) for r in data
                ]
            return []
        except Exception as exc:
            logger.error("Failed to fetch trade history: %s", exc)
            return MCPError(
                code="INTERNAL_ERROR",
                message="Failed to fetch trade history.",
                details={"error": str(exc)},
            )

    # ------------------------------------------------------------------
    # Full request processing (combines middleware + tool dispatch)
    # ------------------------------------------------------------------

    async def invoke_tool(
        self,
        tool_name: str,
        params: dict[str, Any],
        api_key: str | None = None,
        client_id: str = "anonymous",
        headers: dict[str, str] | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Process a full MCP tool invocation through the middleware stack.

        1. Auth validation
        2. Rate limiting
        3. ERC-8004 identity (optional)
        4. Tool dispatch
        5. Logging
        """
        start_time = time.time()

        # Auth middleware
        auth_error = self.apply_auth(api_key)
        if auth_error is not None:
            self.logging_middleware.log_invocation(
                tool_name, client_id, str(params), 0.0, "failure"
            )
            return auth_error.model_dump()

        # Rate limit middleware
        rate_error = self.apply_rate_limit(client_id, now)
        if rate_error is not None:
            self.logging_middleware.log_invocation(
                tool_name, client_id, str(params), 0.0, "failure"
            )
            return rate_error.model_dump()

        # ERC-8004 middleware (optional)
        if headers:
            erc_error = await self.apply_erc8004(headers, b"")
            if erc_error is not None:
                self.logging_middleware.log_invocation(
                    tool_name, client_id, str(params), 0.0, "failure"
                )
                return erc_error.model_dump()

        # Dispatch to tool handler
        result = await self._dispatch_tool(tool_name, params)

        # Log invocation
        elapsed_ms = (time.time() - start_time) * 1000
        status = "failure" if isinstance(result, MCPError) else "success"
        self.logging_middleware.log_invocation(
            tool_name, client_id, str(params), elapsed_ms, status
        )

        if isinstance(result, MCPError):
            return result.model_dump()
        if isinstance(result, BaseModel):
            return result.model_dump()
        if isinstance(result, list):
            return [
                item.model_dump() if isinstance(item, BaseModel) else item
                for item in result
            ]
        return result

    async def _dispatch_tool(
        self, tool_name: str, params: dict[str, Any]
    ) -> Any:
        """Dispatch to the appropriate tool handler based on tool name."""
        handlers = {
            "get_market_status": self.handle_get_market_status,
            "get_portfolio_snapshot": self.handle_get_portfolio_snapshot,
            "get_active_signals": self.handle_get_active_signals,
            "execute_manual_trade": self._dispatch_execute_manual_trade,
            "adjust_strategy_params": self._dispatch_adjust_strategy_params,
            "get_trade_history": self._dispatch_get_trade_history,
        }

        handler = handlers.get(tool_name)
        if handler is None:
            return MCPError(
                code="UNKNOWN_TOOL",
                message=f"Unrecognized tool: '{tool_name}'.",
                details={"available_tools": list(handlers.keys())},
            )

        try:
            return await handler(**params) if params else await handler()
        except TypeError as exc:
            return MCPError(
                code="MALFORMED_REQUEST",
                message=f"Invalid parameters for tool '{tool_name}': {exc}",
                details={"tool": tool_name},
            )

    async def _dispatch_execute_manual_trade(
        self, direction: str = "", amount: float = 0.0, pair: str = ""
    ) -> TradeResult | MCPError:
        """Dispatch wrapper for execute_manual_trade with default params."""
        if not direction:
            return MCPError(
                code="MALFORMED_REQUEST",
                message="Missing required field: 'direction'.",
                details={"field": "direction"},
            )
        if amount <= 0:
            return MCPError(
                code="MALFORMED_REQUEST",
                message="Missing or invalid required field: 'amount'.",
                details={"field": "amount"},
            )
        if not pair:
            return MCPError(
                code="MALFORMED_REQUEST",
                message="Missing required field: 'pair'.",
                details={"field": "pair"},
            )
        return await self.handle_execute_manual_trade(direction, amount, pair)

    async def _dispatch_adjust_strategy_params(
        self, params: dict[str, Any] | None = None, **kwargs: Any
    ) -> AdjustResult | MCPError:
        """Dispatch wrapper for adjust_strategy_params."""
        if params is None:
            params = kwargs if kwargs else {}
        if not isinstance(params, dict):
            return MCPError(
                code="MALFORMED_REQUEST",
                message="Parameter 'params' must be a dictionary of strategy parameters.",
                details={"field": "params", "received_type": type(params).__name__},
            )
        return await self.handle_adjust_strategy_params(params)

    async def _dispatch_get_trade_history(
        self, limit: int = 50
    ) -> list[TradeRecord] | MCPError:
        """Dispatch wrapper for get_trade_history."""
        return await self.handle_get_trade_history(limit)
