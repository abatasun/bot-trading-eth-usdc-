"""Data models module — Pydantic models shared across all MCP agent modules.

Contains SignalPayload, SpendingPolicy, AgentState, CoordinatorState,
AgentMetadata, RiskDecision, AuditEntry, WalletSession, TransactionRequest,
TransactionResult, MonetizationEvent, SubscriptionTier, AgentStatus,
HealthResponse, LatencyMetrics, StateTransitionEvent, PolicyCheckResult,
and AgentHealthStatus enum.
"""

from datetime import date
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, field_validator


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class AgentHealthStatus(str, Enum):
    """Health status for agents tracked by the coordinator."""

    HEALTHY = "healthy"
    UNHEALTHY = "unhealthy"
    FAILED = "failed"


class SubscriptionTier(str, Enum):
    """x402 subscription tiers for signal monetization."""

    SINGLE = "single"
    HOURLY = "hourly"
    DAILY = "daily"


class AgentStatus(str, Enum):
    """Lifecycle status for observable agents."""

    STARTING = "starting"
    RUNNING = "running"
    PAUSED = "paused"
    ERROR = "error"
    STOPPED = "stopped"


# ---------------------------------------------------------------------------
# Signal & Communication Models
# ---------------------------------------------------------------------------


class SignalPayload(BaseModel):
    """Standard inter-agent signal structure."""

    action: Literal["buy", "sell", "hold"]
    confidence: float = Field(ge=0.0, le=1.0)
    source_agent: str = Field(min_length=1, max_length=64)
    timestamp: int = Field(gt=0)  # UTC epoch milliseconds, must be positive
    asset_pair: str = Field(max_length=20)
    timeframe: Literal["1m", "5m", "15m", "1h", "4h", "1d", "1w"]
    indicators: dict[str, float] = Field(default_factory=dict, max_length=20)

    @field_validator("indicators")
    @classmethod
    def _validate_indicator_keys(cls, v: dict[str, float]) -> dict[str, float]:
        """Validate that all indicator keys are at most 32 characters."""
        for key in v:
            if len(key) > 32:
                raise ValueError(
                    f"Indicator key '{key[:35]}...' exceeds maximum length of 32 characters"
                )
        return v


# ---------------------------------------------------------------------------
# Wallet & Spending Models
# ---------------------------------------------------------------------------


class SpendingPolicy(BaseModel):
    """Agentic Wallet spending constraints."""

    max_per_transaction_usdc: float = 500.0
    max_daily_usdc: float = 2000.0
    daily_spent_usdc: float = 0.0
    last_reset_date: str = ""  # ISO date string YYYY-MM-DD

    def can_spend(self, amount_usdc: float) -> "PolicyCheckResult":
        """Check if a transaction amount is allowed by the spending policy.

        Approves if and only if:
        (a) amount does not exceed max_per_transaction_usdc AND
        (b) daily_spent_usdc + amount does not exceed max_daily_usdc.

        When rejected, identifies which specific constraint was violated.
        """
        self.reset_if_new_day()

        # Check per-transaction limit
        if amount_usdc > self.max_per_transaction_usdc:
            return PolicyCheckResult(
                allowed=False,
                violated_constraint="per_transaction",
                current_daily_spent=self.daily_spent_usdc,
                remaining_daily=self.max_daily_usdc - self.daily_spent_usdc,
            )

        # Check daily limit
        projected_daily = self.daily_spent_usdc + amount_usdc
        if projected_daily > self.max_daily_usdc:
            return PolicyCheckResult(
                allowed=False,
                violated_constraint="daily_limit",
                current_daily_spent=self.daily_spent_usdc,
                remaining_daily=self.max_daily_usdc - self.daily_spent_usdc,
            )

        # All checks passed
        return PolicyCheckResult(
            allowed=True,
            violated_constraint="",
            current_daily_spent=self.daily_spent_usdc,
            remaining_daily=self.max_daily_usdc - self.daily_spent_usdc,
        )

    def record_spend(self, amount_usdc: float) -> None:
        """Record a successful spend, incrementing the daily counter."""
        self.reset_if_new_day()
        self.daily_spent_usdc += amount_usdc

    def reset_if_new_day(self) -> None:
        """Reset daily spending counter if a new UTC day has started."""
        today_str = date.today().isoformat()
        if self.last_reset_date != today_str:
            self.daily_spent_usdc = 0.0
            self.last_reset_date = today_str


class PolicyCheckResult(BaseModel):
    """Result of a spending policy check."""

    allowed: bool
    violated_constraint: str = ""  # "per_transaction" or "daily_limit" or ""
    current_daily_spent: float = 0.0
    remaining_daily: float = 0.0


class WalletSession(BaseModel):
    """CDP wallet session state."""

    session_id: str
    wallet_address: str
    chain_id: int
    expires_at: int  # UTC epoch seconds
    is_valid: bool = True


class TransactionRequest(BaseModel):
    """Trade execution request."""

    action: Literal["swap"]
    token_in: str
    token_out: str
    amount_in: float
    min_amount_out: float
    deadline: int  # UTC epoch seconds


class TransactionResult(BaseModel):
    """Trade execution result."""

    tx_hash: str
    gas_used: int
    status: Literal["success", "failed", "pending"]
    amount_out: float = 0.0
    error: str = ""


# ---------------------------------------------------------------------------
# Coordinator & Agent State Models
# ---------------------------------------------------------------------------


class AgentState(BaseModel):
    """Per-agent state in coordinator."""

    agent_id: str
    last_signal: SignalPayload | None = None
    health_status: AgentHealthStatus = AgentHealthStatus.HEALTHY
    last_heartbeat_ts: int = 0
    restart_count: int = 0


class CoordinatorState(BaseModel):
    """Full coordinator state for crash recovery."""

    agents: dict[str, AgentState] = {}
    halt_active: bool = False
    halt_reason: str = ""
    last_updated_ts: int = 0


# ---------------------------------------------------------------------------
# ERC-8004 Identity Models
# ---------------------------------------------------------------------------


class AgentMetadata(BaseModel):
    """On-chain agent identity metadata."""

    name: str = Field(min_length=1, max_length=64)
    strategies: list[str] = Field(max_length=20)
    version: str  # semver X.Y.Z
    operator_contact: str = Field(min_length=1, max_length=128)
    creation_timestamp: int = Field(gt=0)

    @field_validator("strategies")
    @classmethod
    def validate_strategy_items(cls, v: list[str]) -> list[str]:
        """Each strategy item must be at most 32 characters."""
        for i, item in enumerate(v):
            if len(item) > 32:
                raise ValueError(
                    f"Strategy item at index {i} exceeds 32 characters "
                    f"(got {len(item)})"
                )
        return v

    @field_validator("version")
    @classmethod
    def validate_semver(cls, v: str) -> str:
        """Version must match semver format X.Y.Z."""
        import re

        if not re.match(r"^\d+\.\d+\.\d+$", v):
            raise ValueError(
                f"Version must match semver format X.Y.Z, got '{v}'"
            )
        return v


# ---------------------------------------------------------------------------
# Risk & Audit Models
# ---------------------------------------------------------------------------


class RiskDecision(BaseModel):
    """Risk Manager's response to a trade request."""

    approved: bool
    reason: str
    timestamp: int
    signal_ref: str
    decision_type: Literal[
        "allocation", "daily_loss", "gas_cost", "frequency", "reserve", "manual"
    ]


class AuditEntry(BaseModel):
    """Append-only audit trail entry."""

    timestamp: str  # UTC ISO-8601
    decision_type: str
    approved: bool
    triggering_signal: SignalPayload | None
    reasoning: str
    portfolio_state: dict[str, float] = {}


# ---------------------------------------------------------------------------
# Monetization Models
# ---------------------------------------------------------------------------


class MonetizationEvent(BaseModel):
    """Payment and signal delivery log entry."""

    timestamp: str  # UTC ISO-8601
    payer_address: str
    tier: SubscriptionTier
    payment_amount_eth: float
    tx_hash: str
    signal_type: str
    delivery_status: Literal["success", "failure"]


# ---------------------------------------------------------------------------
# Observability Models
# ---------------------------------------------------------------------------


class HealthResponse(BaseModel):
    """Per-agent health info for /api/agents/health."""

    agent_id: str
    status: AgentStatus
    uptime_seconds: float
    last_heartbeat: str  # UTC ISO-8601
    error_count_60m: int


class LatencyMetrics(BaseModel):
    """Rolling 5-minute latency percentiles."""

    p50_ms: float
    p95_ms: float
    p99_ms: float


class StateTransitionEvent(BaseModel):
    """Structured event for agent state changes."""

    agent_id: str
    previous_state: AgentStatus
    new_state: AgentStatus
    timestamp: str  # UTC ISO-8601
    reason: str = Field(max_length=256)
