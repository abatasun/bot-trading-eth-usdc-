"""Unit tests for the MCP Server module.

Tests cover:
- API key validation (AuthMiddleware)
- Rate limiting with sliding window (RateLimitMiddleware)
- Logging middleware (tool invocation logging)
- ERC-8004 identity verification middleware
- Strategy parameter bounds validation
- Spending policy validation for execute_manual_trade
- Tool dispatch and structured error responses
- Full middleware pipeline (invoke_tool)
"""

from __future__ import annotations

import asyncio
import time

import pytest

from src.mcp_agent.mcp_server import (
    AdjustResult,
    ERC8004Middleware,
    InvocationLog,
    LoggingMiddleware,
    MCPError,
    MCPServerApp,
    MarketStatus,
    PortfolioSnapshot,
    RateLimiter,
    SignalInfo,
    TradeRecord,
    TradeResult,
    validate_api_key,
    validate_strategy_params,
    validate_trade_against_policy,
)
from src.mcp_agent.models import SpendingPolicy


# ---------------------------------------------------------------------------
# Tests: API Key Validation (AuthMiddleware)
# ---------------------------------------------------------------------------


class TestApiKeyValidation:
    """Tests for validate_api_key function."""

    def test_valid_key_32_chars(self) -> None:
        key = "a" * 32
        assert validate_api_key(key) is None

    def test_valid_key_128_chars(self) -> None:
        key = "x" * 128
        assert validate_api_key(key) is None

    def test_valid_key_64_chars(self) -> None:
        key = "k" * 64
        assert validate_api_key(key) is None

    def test_rejects_none(self) -> None:
        error = validate_api_key(None)
        assert error is not None
        assert error.code == "AUTH_INVALID_KEY"

    def test_rejects_empty_string(self) -> None:
        error = validate_api_key("")
        assert error is not None
        assert error.code == "AUTH_INVALID_KEY"

    def test_rejects_too_short(self) -> None:
        error = validate_api_key("a" * 31)
        assert error is not None
        assert error.code == "AUTH_INVALID_KEY"

    def test_rejects_too_long(self) -> None:
        error = validate_api_key("a" * 129)
        assert error is not None
        assert error.code == "AUTH_INVALID_KEY"

    def test_does_not_leak_key_existence(self) -> None:
        """Both short and long keys get the same error message."""
        err_short = validate_api_key("abc")
        err_long = validate_api_key("z" * 200)
        assert err_short.message == err_long.message


# ---------------------------------------------------------------------------
# Tests: Rate Limiter (RateLimitMiddleware)
# ---------------------------------------------------------------------------


class TestRateLimiter:
    """Tests for RateLimiter class."""

    def test_allows_first_request(self) -> None:
        rl = RateLimiter(max_requests=60, window_seconds=60.0)
        error = rl.allow("client1", now=1000.0)
        assert error is None

    def test_allows_up_to_max_requests(self) -> None:
        rl = RateLimiter(max_requests=5, window_seconds=60.0)
        for i in range(5):
            error = rl.allow("client1", now=1000.0 + i)
            assert error is None

    def test_rejects_over_max_requests(self) -> None:
        rl = RateLimiter(max_requests=5, window_seconds=60.0)
        for i in range(5):
            rl.allow("client1", now=1000.0 + i)

        error = rl.allow("client1", now=1004.5)
        assert error is not None
        assert error.code == "RATE_LIMIT_EXCEEDED"
        assert "retry_after_seconds" in error.details

    def test_allows_after_window_expires(self) -> None:
        rl = RateLimiter(max_requests=5, window_seconds=60.0)
        for i in range(5):
            rl.allow("client1", now=1000.0 + i)

        # After window expires, should allow again
        error = rl.allow("client1", now=1061.0)
        assert error is None

    def test_sliding_window_partial_expiry(self) -> None:
        rl = RateLimiter(max_requests=3, window_seconds=10.0)
        rl.allow("client1", now=100.0)
        rl.allow("client1", now=105.0)
        rl.allow("client1", now=109.0)

        # At t=110, first request (t=100) has expired
        error = rl.allow("client1", now=111.0)
        assert error is None

    def test_independent_clients(self) -> None:
        rl = RateLimiter(max_requests=2, window_seconds=60.0)
        rl.allow("client1", now=1000.0)
        rl.allow("client1", now=1001.0)

        # client1 is at limit, but client2 should be fine
        error = rl.allow("client2", now=1002.0)
        assert error is None

    def test_retry_after_seconds_calculation(self) -> None:
        rl = RateLimiter(max_requests=2, window_seconds=60.0)
        rl.allow("client1", now=1000.0)
        rl.allow("client1", now=1030.0)

        error = rl.allow("client1", now=1050.0)
        assert error is not None
        # Oldest request at t=1000, window=60s, so expires at t=1060
        # retry_after = 1060 - 1050 = 10.0
        assert error.details["retry_after_seconds"] == 10.0

    def test_check_without_record(self) -> None:
        rl = RateLimiter(max_requests=1, window_seconds=60.0)
        # check() doesn't record
        error = rl.check("client1", now=1000.0)
        assert error is None
        error = rl.check("client1", now=1001.0)
        assert error is None  # still allowed because nothing was recorded


# ---------------------------------------------------------------------------
# Tests: Logging Middleware
# ---------------------------------------------------------------------------


class TestLoggingMiddleware:
    """Tests for LoggingMiddleware class."""

    def test_logs_invocation(self) -> None:
        lm = LoggingMiddleware()
        entry = lm.log_invocation(
            tool_name="get_market_status",
            caller_id="client1",
            params='{"foo": "bar"}',
            response_time_ms=42.5,
            status="success",
        )
        assert entry.tool_name == "get_market_status"
        assert entry.caller_id == "client1"
        assert entry.response_time_ms == 42.5
        assert entry.status == "success"
        assert len(lm.logs) == 1

    def test_truncates_params_to_1024(self) -> None:
        lm = LoggingMiddleware()
        long_params = "x" * 2000
        entry = lm.log_invocation(
            tool_name="test",
            caller_id="c1",
            params=long_params,
            response_time_ms=1.0,
            status="success",
        )
        assert len(entry.params) == 1024

    def test_multiple_logs_accumulate(self) -> None:
        lm = LoggingMiddleware()
        for i in range(5):
            lm.log_invocation(f"tool_{i}", "c1", "{}", 1.0, "success")
        assert len(lm.logs) == 5



# ---------------------------------------------------------------------------
# Tests: ERC-8004 Middleware
# ---------------------------------------------------------------------------


class TestERC8004Middleware:
    """Tests for ERC8004Middleware class."""

    @pytest.mark.asyncio
    async def test_allows_when_no_headers(self) -> None:
        mw = ERC8004Middleware()
        error = await mw.verify_identity({}, b"payload")
        assert error is None

    @pytest.mark.asyncio
    async def test_rejects_partial_headers_address_only(self) -> None:
        mw = ERC8004Middleware()
        headers = {"X-Agent-Address": "0x" + "a" * 40}
        error = await mw.verify_identity(headers, b"payload")
        assert error is not None
        assert error.code == "ERC8004_INCOMPLETE"

    @pytest.mark.asyncio
    async def test_rejects_partial_headers_signature_only(self) -> None:
        mw = ERC8004Middleware()
        headers = {"X-Agent-Signature": "0x" + "b" * 64}
        error = await mw.verify_identity(headers, b"payload")
        assert error is not None
        assert error.code == "ERC8004_INCOMPLETE"

    @pytest.mark.asyncio
    async def test_allows_in_degraded_mode(self) -> None:
        """When no verify_func is configured, allows through with warning."""
        mw = ERC8004Middleware(verify_func=None)
        headers = {
            "X-Agent-Address": "0x" + "a" * 40,
            "X-Agent-Signature": "0x" + "b" * 64,
        }
        error = await mw.verify_identity(headers, b"payload")
        assert error is None

    @pytest.mark.asyncio
    async def test_rejects_invalid_signature(self) -> None:
        async def mock_verify(address, sig, payload):
            return False

        mw = ERC8004Middleware(verify_func=mock_verify)
        headers = {
            "X-Agent-Address": "0x" + "a" * 40,
            "X-Agent-Signature": "0x" + "b" * 64,
        }
        error = await mw.verify_identity(headers, b"payload")
        assert error is not None
        assert error.code == "ERC8004_INVALID"

    @pytest.mark.asyncio
    async def test_accepts_valid_signature(self) -> None:
        async def mock_verify(address, sig, payload):
            return True

        mw = ERC8004Middleware(verify_func=mock_verify)
        headers = {
            "X-Agent-Address": "0x" + "a" * 40,
            "X-Agent-Signature": "0x" + "b" * 64,
        }
        error = await mw.verify_identity(headers, b"payload")
        assert error is None


# ---------------------------------------------------------------------------
# Tests: Strategy Parameter Bounds Validation
# ---------------------------------------------------------------------------


class TestStrategyParamValidation:
    """Tests for validate_strategy_params function."""

    def test_valid_params(self) -> None:
        params = {"rsi_oversold": 30.0, "confidence_threshold": 0.8}
        error = validate_strategy_params(params)
        assert error is None

    def test_rejects_unknown_param(self) -> None:
        params = {"unknown_param": 5.0}
        error = validate_strategy_params(params)
        assert error is not None
        assert error.code == "PARAM_UNKNOWN"

    def test_rejects_below_min(self) -> None:
        params = {"rsi_oversold": 5.0}  # min is 10.0
        error = validate_strategy_params(params)
        assert error is not None
        assert error.code == "PARAM_OUT_OF_BOUNDS"
        assert error.details["min"] == 10.0

    def test_rejects_above_max(self) -> None:
        params = {"rsi_oversold": 50.0}  # max is 40.0
        error = validate_strategy_params(params)
        assert error is not None
        assert error.code == "PARAM_OUT_OF_BOUNDS"
        assert error.details["max"] == 40.0

    def test_accepts_at_boundaries(self) -> None:
        params = {"rsi_oversold": 10.0}  # exactly at min
        assert validate_strategy_params(params) is None

        params = {"rsi_oversold": 40.0}  # exactly at max
        assert validate_strategy_params(params) is None

    def test_rejects_non_numeric(self) -> None:
        params = {"rsi_oversold": "thirty"}
        error = validate_strategy_params(params)
        assert error is not None
        assert error.code == "PARAM_INVALID_TYPE"

    def test_custom_bounds(self) -> None:
        custom_bounds = {"my_param": (0.0, 100.0)}
        params = {"my_param": 50.0}
        error = validate_strategy_params(params, bounds=custom_bounds)
        assert error is None

    def test_empty_params_with_custom_bounds(self) -> None:
        """Empty params dict should pass validation."""
        error = validate_strategy_params({})
        assert error is None


# ---------------------------------------------------------------------------
# Tests: Spending Policy Validation
# ---------------------------------------------------------------------------


class TestSpendingPolicyValidation:
    """Tests for validate_trade_against_policy function."""

    def test_allows_within_limits(self) -> None:
        policy = SpendingPolicy(
            max_per_transaction_usdc=500.0,
            max_daily_usdc=2000.0,
            daily_spent_usdc=0.0,
        )
        error = validate_trade_against_policy(100.0, policy)
        assert error is None

    def test_rejects_over_per_transaction(self) -> None:
        policy = SpendingPolicy(max_per_transaction_usdc=500.0, max_daily_usdc=2000.0)
        error = validate_trade_against_policy(501.0, policy)
        assert error is not None
        assert error.code == "POLICY_VIOLATION"
        assert error.details["violated_constraint"] == "per_transaction"

    def test_rejects_over_daily_limit(self) -> None:
        policy = SpendingPolicy(
            max_per_transaction_usdc=500.0,
            max_daily_usdc=2000.0,
            daily_spent_usdc=1800.0,
        )
        error = validate_trade_against_policy(300.0, policy)
        assert error is not None
        assert error.code == "POLICY_VIOLATION"
        assert error.details["violated_constraint"] == "daily_limit"

    def test_allows_exactly_at_per_transaction_limit(self) -> None:
        policy = SpendingPolicy(max_per_transaction_usdc=500.0, max_daily_usdc=2000.0)
        error = validate_trade_against_policy(500.0, policy)
        assert error is None

    def test_allows_exactly_filling_daily_limit(self) -> None:
        policy = SpendingPolicy(
            max_per_transaction_usdc=500.0,
            max_daily_usdc=2000.0,
            daily_spent_usdc=1500.0,
        )
        error = validate_trade_against_policy(500.0, policy)
        assert error is None



# ---------------------------------------------------------------------------
# Tests: MCPServerApp Tool Handlers
# ---------------------------------------------------------------------------


class TestMCPServerToolHandlers:
    """Tests for MCPServerApp tool handler methods."""

    @pytest.fixture
    def server(self) -> MCPServerApp:
        """Create a server with mock providers."""

        async def mock_market_data():
            return MarketStatus(
                price_usdc=2500.0,
                rsi=45.0,
                trend_regime="neutral",
                atr=80.0,
                volume_24h=1000000.0,
                timestamp=int(time.time()),
            )

        async def mock_portfolio():
            return PortfolioSnapshot(
                eth_balance=2.0,
                usdc_balance=5000.0,
                total_value_usdc=10000.0,
                allocation={"accumulator": 50.0, "bottom_detector": 30.0},
                last_updated=int(time.time()),
            )

        async def mock_signals():
            return [
                SignalInfo(
                    action="buy",
                    confidence=0.85,
                    source_agent="bottom_detector",
                    asset_pair="ETH/USDC",
                    timestamp=int(time.time()),
                )
            ]

        async def mock_trade_executor(direction, amount, pair):
            return TradeResult(
                success=True,
                tx_hash="0x" + "a" * 64,
                amount_executed=amount,
            )

        async def mock_trade_history(limit):
            return [
                TradeRecord(
                    timestamp=int(time.time()),
                    direction="buy",
                    amount=100.0,
                    pair="ETH/USDC",
                    price=2500.0,
                    tx_hash="0x" + "b" * 64,
                    status="success",
                )
            ]

        return MCPServerApp(
            spending_policy=SpendingPolicy(
                max_per_transaction_usdc=500.0,
                max_daily_usdc=2000.0,
            ),
            market_data_provider=mock_market_data,
            portfolio_provider=mock_portfolio,
            signal_provider=mock_signals,
            trade_executor=mock_trade_executor,
            trade_history_provider=mock_trade_history,
        )

    @pytest.mark.asyncio
    async def test_get_market_status(self, server: MCPServerApp) -> None:
        result = await server.handle_get_market_status()
        assert isinstance(result, MarketStatus)
        assert result.price_usdc == 2500.0
        assert result.rsi == 45.0

    @pytest.mark.asyncio
    async def test_get_market_status_caches(self, server: MCPServerApp) -> None:
        result1 = await server.handle_get_market_status()
        result2 = await server.handle_get_market_status()
        # Should return cached result (same object)
        assert result1 == result2

    @pytest.mark.asyncio
    async def test_get_market_status_no_provider(self) -> None:
        server = MCPServerApp()
        result = await server.handle_get_market_status()
        assert isinstance(result, MCPError)
        assert result.code == "SERVICE_UNAVAILABLE"

    @pytest.mark.asyncio
    async def test_get_portfolio_snapshot(self, server: MCPServerApp) -> None:
        result = await server.handle_get_portfolio_snapshot()
        assert isinstance(result, PortfolioSnapshot)
        assert result.eth_balance == 2.0

    @pytest.mark.asyncio
    async def test_get_active_signals(self, server: MCPServerApp) -> None:
        result = await server.handle_get_active_signals()
        assert isinstance(result, list)
        assert len(result) == 1
        assert result[0].action == "buy"

    @pytest.mark.asyncio
    async def test_execute_manual_trade_success(self, server: MCPServerApp) -> None:
        result = await server.handle_execute_manual_trade("buy", 100.0, "ETH/USDC")
        assert isinstance(result, TradeResult)
        assert result.success is True

    @pytest.mark.asyncio
    async def test_execute_manual_trade_invalid_direction(
        self, server: MCPServerApp
    ) -> None:
        result = await server.handle_execute_manual_trade("hold", 100.0, "ETH/USDC")
        assert isinstance(result, MCPError)
        assert result.code == "MALFORMED_REQUEST"

    @pytest.mark.asyncio
    async def test_execute_manual_trade_invalid_amount(
        self, server: MCPServerApp
    ) -> None:
        result = await server.handle_execute_manual_trade("buy", -10.0, "ETH/USDC")
        assert isinstance(result, MCPError)
        assert result.code == "MALFORMED_REQUEST"

    @pytest.mark.asyncio
    async def test_execute_manual_trade_invalid_pair(
        self, server: MCPServerApp
    ) -> None:
        result = await server.handle_execute_manual_trade("buy", 100.0, "BTC/USDC")
        assert isinstance(result, MCPError)
        assert result.code == "MALFORMED_REQUEST"

    @pytest.mark.asyncio
    async def test_execute_manual_trade_policy_violation(
        self, server: MCPServerApp
    ) -> None:
        result = await server.handle_execute_manual_trade("buy", 600.0, "ETH/USDC")
        assert isinstance(result, MCPError)
        assert result.code == "POLICY_VIOLATION"
        assert result.details["violated_constraint"] == "per_transaction"

    @pytest.mark.asyncio
    async def test_adjust_strategy_params_success(
        self, server: MCPServerApp
    ) -> None:
        result = await server.handle_adjust_strategy_params(
            {"rsi_oversold": 25.0, "confidence_threshold": 0.8}
        )
        assert isinstance(result, AdjustResult)
        assert result.success is True
        assert result.applied_params == {"rsi_oversold": 25.0, "confidence_threshold": 0.8}

    @pytest.mark.asyncio
    async def test_adjust_strategy_params_out_of_bounds(
        self, server: MCPServerApp
    ) -> None:
        result = await server.handle_adjust_strategy_params({"rsi_oversold": 5.0})
        assert isinstance(result, MCPError)
        assert result.code == "PARAM_OUT_OF_BOUNDS"

    @pytest.mark.asyncio
    async def test_adjust_strategy_params_empty(
        self, server: MCPServerApp
    ) -> None:
        result = await server.handle_adjust_strategy_params({})
        assert isinstance(result, MCPError)
        assert result.code == "MALFORMED_REQUEST"

    @pytest.mark.asyncio
    async def test_get_trade_history(self, server: MCPServerApp) -> None:
        result = await server.handle_get_trade_history(10)
        assert isinstance(result, list)
        assert len(result) == 1
        assert result[0].direction == "buy"

    @pytest.mark.asyncio
    async def test_get_trade_history_invalid_limit(
        self, server: MCPServerApp
    ) -> None:
        result = await server.handle_get_trade_history(0)
        assert isinstance(result, MCPError)
        assert result.code == "MALFORMED_REQUEST"


# ---------------------------------------------------------------------------
# Tests: Full Middleware Pipeline (invoke_tool)
# ---------------------------------------------------------------------------


class TestInvokeTool:
    """Tests for the full invoke_tool pipeline."""

    @pytest.fixture
    def server(self) -> MCPServerApp:
        async def mock_market_data():
            return MarketStatus(
                price_usdc=2500.0,
                rsi=45.0,
                trend_regime="neutral",
                atr=80.0,
                volume_24h=1000000.0,
                timestamp=int(time.time()),
            )

        return MCPServerApp(market_data_provider=mock_market_data)

    @pytest.mark.asyncio
    async def test_rejects_invalid_api_key(self, server: MCPServerApp) -> None:
        result = await server.invoke_tool(
            tool_name="get_market_status",
            params={},
            api_key="short",
            client_id="c1",
        )
        assert result["error"] is True
        assert result["code"] == "AUTH_INVALID_KEY"

    @pytest.mark.asyncio
    async def test_rejects_rate_limited(self, server: MCPServerApp) -> None:
        valid_key = "k" * 64
        # Fill up rate limit
        for i in range(60):
            await server.invoke_tool(
                tool_name="get_market_status",
                params={},
                api_key=valid_key,
                client_id="c1",
                now=1000.0 + i * 0.5,
            )

        # Next request should be rate limited
        result = await server.invoke_tool(
            tool_name="get_market_status",
            params={},
            api_key=valid_key,
            client_id="c1",
            now=1029.0,
        )
        assert result["error"] is True
        assert result["code"] == "RATE_LIMIT_EXCEEDED"

    @pytest.mark.asyncio
    async def test_rejects_unknown_tool(self, server: MCPServerApp) -> None:
        valid_key = "k" * 64
        result = await server.invoke_tool(
            tool_name="nonexistent_tool",
            params={},
            api_key=valid_key,
            client_id="c1",
        )
        assert result["error"] is True
        assert result["code"] == "UNKNOWN_TOOL"

    @pytest.mark.asyncio
    async def test_successful_tool_call(self, server: MCPServerApp) -> None:
        valid_key = "k" * 64
        result = await server.invoke_tool(
            tool_name="get_market_status",
            params={},
            api_key=valid_key,
            client_id="c1",
        )
        assert "error" not in result or result.get("error") is not True
        assert result["price_usdc"] == 2500.0

    @pytest.mark.asyncio
    async def test_logs_invocations(self, server: MCPServerApp) -> None:
        valid_key = "k" * 64
        await server.invoke_tool(
            tool_name="get_market_status",
            params={},
            api_key=valid_key,
            client_id="c1",
        )
        assert len(server.logging_middleware.logs) == 1
        log = server.logging_middleware.logs[0]
        assert log.tool_name == "get_market_status"
        assert log.caller_id == "c1"
        assert log.status == "success"

    @pytest.mark.asyncio
    async def test_logs_failures(self, server: MCPServerApp) -> None:
        await server.invoke_tool(
            tool_name="get_market_status",
            params={},
            api_key="bad",
            client_id="c1",
        )
        assert len(server.logging_middleware.logs) == 1
        log = server.logging_middleware.logs[0]
        assert log.status == "failure"
