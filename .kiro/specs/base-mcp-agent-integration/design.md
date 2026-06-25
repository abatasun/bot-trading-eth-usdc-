# Design Document: Base MCP Agent Integration

## Overview

This design transforms the existing monolithic ETH/USDC trading bot into a multi-agent system integrated with the Base MCP ecosystem. The integration introduces:

1. **Agentic Wallet** via Coinbase CDP (`coinbase-agentkit`) replacing direct private key signing
2. **MCP Server** via FastMCP exposing bot capabilities as tools for AI clients
3. **Multi-Agent Architecture** with independent Bottom Detector, Accumulator, and Risk Manager agents coordinated via an Agent Coordinator
4. **ERC-8004 On-Chain Identity** for verifiable agent identity in the Base ecosystem
5. **x402 Payment Protocol** for monetizing trading signals
6. **Dual-Mode Migration** enabling gradual transition without downtime

The system continues to run on Base L2 (chain ID 8453), trading ETH/USDC via Uniswap V3, but replaces the `Web3Stack` + private key execution path with the CDP Agentic Wallet when in MCP mode.

### Key Design Decisions

| Decision | Rationale |
|----------|-----------|
| FastMCP for MCP Server | Official Python MCP SDK; decorator-based, minimal boilerplate |
| `coinbase-agentkit` for wallet | Official CDP Python SDK with built-in spending policies |
| JSON file for coordinator state | Matches existing state persistence pattern (logs/*.json) |
| asyncio multiprocess agents | Each agent runs as independent async process for fault isolation |
| Pydantic models for Signal_Payload | Consistent with existing codebase (pydantic-settings) |
| Append-only JSONL for audit trail | Simple, tamper-evident, no DB dependency |

## Architecture

```mermaid
graph TB
    subgraph "External Clients"
        Claude[Claude / Cursor / ChatGPT]
        ExtAgent[External Agents]
    end

    subgraph "MCP Layer"
        MCPServer[MCP Server<br/>FastMCP + Auth + Rate Limit]
        x402EP[x402 Signal Endpoint<br/>HTTP 402 Payment Gate]
    end

    subgraph "Agent Coordinator"
        AC[Agent Coordinator<br/>Lifecycle + Signal Routing]
        SharedState[(agent_coordinator_state.json)]
    end

    subgraph "Trading Agents"
        BDA[Bottom Detector Agent<br/>Multi-Asset + Macro]
        ACCA[Accumulator Agent<br/>Swing + Scalp]
        RMA[Risk Manager Agent<br/>Portfolio Guard]
    end

    subgraph "Execution Layer"
        AW[Agentic Wallet<br/>CDP AgentKit]
        LegacyW[Legacy Web3Stack<br/>Private Key]
        ModeSwitch{EXECUTION_MODE}
    end

    subgraph "On-Chain"
        Base[Base L2<br/>Uniswap V3]
        ERC8004[ERC-8004 Registry]
    end

    subgraph "Infrastructure"
        TG[Telegram Alerts]
        Dashboard[Dashboard API<br/>/api/bots + /api/mcp/]
        AuditLog[(Audit Trail JSONL)]
    end

    Claude -->|MCP Protocol| MCPServer
    ExtAgent -->|x402 Payment| x402EP
    ExtAgent -->|ERC-8004 Auth| MCPServer

    MCPServer --> AC
    x402EP --> BDA

    AC --> BDA
    AC --> ACCA
    AC --> RMA
    AC --> SharedState

    BDA -->|Signal_Payload| AC
    AC -->|Relay Signal| ACCA
    ACCA -->|Risk Check| RMA
    RMA -->|Approve/Reject| ACCA

    ModeSwitch -->|mcp| AW
    ModeSwitch -->|legacy| LegacyW
    ACCA --> ModeSwitch
    AW --> Base
    LegacyW --> Base

    BDA --> ERC8004
    ACCA --> ERC8004
    RMA --> ERC8004

    RMA --> TG
    AC --> TG
    AC --> Dashboard
    RMA --> AuditLog
```

### Process Architecture

Each agent runs as an independent `asyncio` process spawned by the Agent Coordinator:

```mermaid
sequenceDiagram
    participant AC as Agent Coordinator
    participant BDA as Bottom Detector Agent
    participant RMA as Risk Manager Agent
    participant ACCA as Accumulator Agent
    participant AW as Agentic Wallet

    AC->>BDA: spawn process
    AC->>RMA: spawn process
    AC->>ACCA: spawn process

    loop Every 10s
        AC->>BDA: heartbeat ping
        BDA-->>AC: heartbeat ack
        AC->>RMA: heartbeat ping
        RMA-->>AC: heartbeat ack
        AC->>ACCA: heartbeat ping
        ACCA-->>AC: heartbeat ack
    end

    BDA->>AC: Signal_Payload (buy, confidence=0.85)
    AC->>ACCA: relay Signal_Payload (<500ms)
    ACCA->>RMA: request risk confirmation
    RMA-->>ACCA: approved (within 5s)
    ACCA->>AW: execute trade
    AW-->>ACCA: tx_hash
```

## Components and Interfaces

### 1. Agentic Wallet Module (`src/mcp_agent/wallet.py`)

Wraps `coinbase-agentkit` to provide transaction execution with spending policies.

```python
class AgenticWallet:
    """CDP Agentic Wallet wrapper with spending policy enforcement."""

    async def authenticate(self) -> WalletSession
    async def submit_transaction(self, tx: TransactionRequest) -> TransactionResult
    async def check_spending_policy(self, amount_usdc: float) -> PolicyCheckResult
    async def get_balance(self) -> WalletBalance
    async def refresh_session(self) -> bool
    @property
    def is_session_valid(self) -> bool
    @property
    def chain_id(self) -> int  # 8453 or 84532
```

### 2. MCP Server (`src/mcp_agent/mcp_server.py`)

FastMCP-based server exposing trading bot tools.

```python
# Tools exposed via MCP protocol:
@mcp.tool()
async def get_market_status() -> MarketStatus: ...

@mcp.tool()
async def get_portfolio_snapshot() -> PortfolioSnapshot: ...

@mcp.tool()
async def get_active_signals() -> list[SignalInfo]: ...

@mcp.tool()
async def execute_manual_trade(direction: str, amount: float, pair: str) -> TradeResult: ...

@mcp.tool()
async def adjust_strategy_params(params: dict) -> AdjustResult: ...

@mcp.tool()
async def get_trade_history(limit: int = 50) -> list[TradeRecord]: ...
```

**Middleware Stack:**
- `AuthMiddleware` — API key validation (32-128 chars)
- `RateLimitMiddleware` — 60 req/min sliding window per client
- `LoggingMiddleware` — tool invocation logging
- `ERC8004Middleware` — agent identity verification (optional)

### 3. Agent Coordinator (`src/mcp_agent/coordinator.py`)

Manages agent lifecycle, signal routing, and conflict resolution.

```python
class AgentCoordinator:
    """Orchestrates multi-agent lifecycle and communication."""

    async def start_all_agents(self) -> None
    async def stop_all_agents(self) -> None
    async def health_check_loop(self) -> None  # every 10s
    async def route_signal(self, signal: SignalPayload, source: str) -> None
    async def resolve_conflict(self, signals: list[SignalPayload]) -> SignalPayload | None
    async def broadcast_halt(self, reason: str) -> None
    async def restart_agent(self, agent_id: str) -> bool
    def save_state(self) -> None  # atomic write to JSON
    def load_state(self) -> CoordinatorState  # crash recovery
```

### 4. Risk Manager Agent (`src/mcp_agent/risk_agent.py`)

Portfolio-wide risk enforcement with audit trail.

```python
class RiskManagerAgent:
    """Autonomous risk control agent."""

    async def confirm_trade(self, signal: SignalPayload) -> RiskDecision
    async def check_allocation_limits(self, strategy: str, amount: float) -> bool
    async def check_daily_loss_limit(self) -> bool
    async def check_gas_cost(self, estimated_gas_eth: float) -> bool
    async def check_trade_frequency(self) -> bool
    async def check_eth_reserve(self) -> bool
    async def halt_trading(self, reason: str) -> None
    async def resume_trading(self) -> None
    async def generate_daily_summary(self) -> DailySummary
    def append_audit_entry(self, entry: AuditEntry) -> None
```

### 5. Bottom Detector Agent (`src/mcp_agent/bottom_agent.py`)

Wraps existing `src/bottom_detector` and `src/macro_bottom_detector` as an independent agent.

```python
class BottomDetectorAgent:
    """Autonomous bottom detection agent publishing signals."""

    async def run_detection_cycle(self) -> SignalPayload | None
    async def heartbeat(self) -> HeartbeatResponse
    async def get_current_state(self) -> DetectorState
```

### 6. Accumulator Agent (`src/mcp_agent/accumulator_agent.py`)

Wraps existing `src/accumulator_swing` and `src/accumulator_scalp` as an independent agent.

```python
class AccumulatorAgent:
    """Autonomous accumulator agent executing trades on signals."""

    async def handle_signal(self, signal: SignalPayload) -> TradeResult | None
    async def heartbeat(self) -> HeartbeatResponse
    async def get_current_state(self) -> AccumulatorState
```

### 7. ERC-8004 Identity Module (`src/mcp_agent/identity.py`)

On-chain identity registration and verification.

```python
class AgentIdentity:
    """ERC-8004 on-chain identity management."""

    async def register(self, metadata: AgentMetadata) -> RegistrationResult
    async def update_metadata(self, metadata: AgentMetadata) -> UpdateResult
    async def verify_peer(self, address: str, signature: bytes, payload: bytes) -> bool
    def sign_request(self, payload: bytes) -> bytes
    @property
    def identity_proof_headers(self) -> dict[str, str]
```

### 8. Strategy Publisher (`src/mcp_agent/publisher.py`)

x402 payment-gated signal publishing.

```python
class StrategyPublisher:
    """x402 payment-gated signal publisher."""

    async def handle_signal_request(self, request: SignalRequest) -> SignalResponse
    async def verify_payment(self, payment_proof: PaymentProof) -> bool
    async def check_subscription(self, payer: str) -> SubscriptionTier | None
    def log_monetization_event(self, event: MonetizationEvent) -> None
```

### 9. Migration Manager (`src/mcp_agent/migration.py`)

Handles state migration between legacy and MCP modes.

```python
class MigrationManager:
    """Manages dual-mode operation and state migration."""

    async def migrate_to_mcp(self) -> MigrationResult
    async def rollback_to_legacy(self) -> None
    async def sync_dual_mode_state(self) -> SyncResult
    def verify_migration_integrity(self, source: dict, dest: dict) -> bool
    @property
    def execution_mode(self) -> Literal["legacy", "mcp", "dual"]
```

## Data Models

### Signal Payload

```python
from pydantic import BaseModel, Field
from typing import Literal

class SignalPayload(BaseModel):
    """Standard inter-agent signal structure."""
    action: Literal["buy", "sell", "hold"]
    confidence: float = Field(ge=0.0, le=1.0)
    source_agent: str = Field(max_length=64)
    timestamp: int  # UTC epoch milliseconds
    asset_pair: str = Field(max_length=20)  # e.g., "ETH/USDC"
    timeframe: Literal["1m", "5m", "15m", "1h", "4h", "1d", "1w"]
    indicators: dict[str, float] = Field(default_factory=dict, max_length=20)
    # Each key max 32 chars, values numeric
```

### Spending Policy

```python
class SpendingPolicy(BaseModel):
    """Agentic Wallet spending constraints."""
    max_per_transaction_usdc: float = 500.0
    max_daily_usdc: float = 2000.0
    daily_spent_usdc: float = 0.0
    last_reset_date: str = ""  # ISO date string

    def can_spend(self, amount_usdc: float) -> PolicyCheckResult: ...
    def record_spend(self, amount_usdc: float) -> None: ...
    def reset_if_new_day(self) -> None: ...
```

### Coordinator State

```python
class AgentHealthStatus(str, Enum):
    HEALTHY = "healthy"
    UNHEALTHY = "unhealthy"
    FAILED = "failed"

class AgentState(BaseModel):
    """Per-agent state in coordinator."""
    agent_id: str
    last_signal: SignalPayload | None = None
    health_status: AgentHealthStatus = AgentHealthStatus.HEALTHY
    last_heartbeat_ts: int = 0  # UTC epoch ms
    restart_count: int = 0

class CoordinatorState(BaseModel):
    """Full coordinator state for crash recovery."""
    agents: dict[str, AgentState] = {}
    halt_active: bool = False
    halt_reason: str = ""
    last_updated_ts: int = 0
```

### ERC-8004 Metadata

```python
class AgentMetadata(BaseModel):
    """On-chain agent identity metadata."""
    name: str = Field(min_length=1, max_length=64)
    strategies: list[str] = Field(max_length=20)  # each max 32 chars
    version: str  # semver X.Y.Z
    operator_contact: str = Field(min_length=1, max_length=128)
    creation_timestamp: int  # UTC epoch seconds
```

### Risk Decision & Audit

```python
class RiskDecision(BaseModel):
    """Risk Manager's response to a trade request."""
    approved: bool
    reason: str
    timestamp: int  # UTC epoch ms
    signal_ref: str  # reference to triggering signal
    decision_type: Literal["allocation", "daily_loss", "gas_cost", "frequency", "reserve", "manual"]

class AuditEntry(BaseModel):
    """Append-only audit trail entry."""
    timestamp: str  # UTC ISO-8601
    decision_type: str
    approved: bool
    triggering_signal: SignalPayload | None
    reasoning: str
    portfolio_state: dict[str, float] = {}
```

### Wallet & Transaction Models

```python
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
    token_in: str  # address
    token_out: str  # address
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
```

### Monetization Models

```python
class SubscriptionTier(str, Enum):
    SINGLE = "single"
    HOURLY = "hourly"
    DAILY = "daily"

class MonetizationEvent(BaseModel):
    """Payment and signal delivery log entry."""
    timestamp: str  # UTC ISO-8601
    payer_address: str
    tier: SubscriptionTier
    payment_amount_eth: float
    tx_hash: str
    signal_type: str  # "bullish" or "bearish"
    delivery_status: Literal["success", "failure"]
```

### Observability Models

```python
class AgentStatus(str, Enum):
    STARTING = "starting"
    RUNNING = "running"
    PAUSED = "paused"
    ERROR = "error"
    STOPPED = "stopped"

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
```

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: Spending Policy Enforcement

*For any* transaction amount and daily spending history, the SpendingPolicy SHALL approve the transaction if and only if (a) the amount does not exceed the configured per-transaction maximum AND (b) the cumulative daily spend plus the new amount does not exceed the configured daily limit. When rejected, the policy SHALL identify which specific constraint was violated.

**Validates: Requirements 1.3, 1.4, 2.3, 2.10**

### Property 2: API Key Validation

*For any* string provided as an API key, the MCP Server SHALL accept it as valid if and only if it is a non-empty string with length between 32 and 128 characters (inclusive). All other strings SHALL be rejected.

**Validates: Requirements 2.4**

### Property 3: Rate Limiting Sliding Window

*For any* sequence of request timestamps from a single client, the rate limiter SHALL allow a request if and only if fewer than 60 requests from that client have occurred within the preceding 60-second sliding window. When a request is rejected, the response SHALL include the correct number of seconds until the oldest request in the window expires.

**Validates: Requirements 2.6, 2.9**

### Property 4: Malformed Request Error Handling

*For any* MCP request that has missing required fields, references an unrecognized tool name, or contains an unparseable payload, the MCP Server SHALL return a structured error response containing an error code and a human-readable description. The server SHALL NOT crash or return an unstructured response.

**Validates: Requirements 2.5**

### Property 5: Strategy Parameter Bounds Validation

*For any* parameter name and value submitted via `adjust_strategy_params`, the MCP Server SHALL accept the value if and only if it falls within the configured bounds for that parameter. Values outside bounds SHALL be rejected with an error identifying the parameter and its valid range.

**Validates: Requirements 2.7**

### Property 6: Signal Payload Validation

*For any* Signal_Payload instance, it SHALL be considered valid if and only if: action is one of (buy, sell, hold), confidence is in [0.0, 1.0], source_agent is a non-empty string of at most 64 characters, timestamp is a positive integer, asset_pair is at most 20 characters, timeframe is one of (1m, 5m, 15m, 1h, 4h, 1d, 1w), and indicators has at most 20 entries with keys of at most 32 characters and numeric values.

**Validates: Requirements 3.3**

### Property 7: Conflict Resolution Priority

*For any* set of signals received within a 2-second window where at least two signals have opposing actions (buy vs sell, or buy/sell vs hold), the Agent Coordinator SHALL resolve the conflict by selecting the signal from the highest-priority agent according to the hierarchy: Risk_Manager_Agent > Bottom_Detector_Agent > Accumulator_Agent, discarding all lower-priority conflicting signals.

**Validates: Requirements 3.8**

### Property 8: Coordinator State Round-Trip

*For any* valid CoordinatorState object, writing it to the state file and reading it back SHALL produce an equivalent object with identical field values for all agents' health status, last signal, heartbeat timestamps, and restart counts.

**Validates: Requirements 3.9**

### Property 9: ERC-8004 Metadata Validation

*For any* AgentMetadata instance, it SHALL be considered valid if and only if: name is 1-64 characters, strategies list has at most 20 items each at most 32 characters, version matches semver format X.Y.Z, operator_contact is 1-128 characters, and creation_timestamp is a positive integer.

**Validates: Requirements 4.2**

### Property 10: ERC-8004 Signature Integrity

*For any* request payload, signing it with the agent's wallet key and then verifying the signature against the agent's registered address SHALL succeed. Conversely, *for any* request with a signature that does not match the claimed address (wrong key, tampered payload, or unregistered address), verification SHALL fail and the request SHALL be rejected.

**Validates: Requirements 4.3, 4.4**

### Property 11: x402 Payment Gate

*For any* signal request that does not include a valid payment proof, the Strategy Publisher SHALL respond with HTTP 402 containing: the required payment amount, the accepted payment network (Base L2), and the recipient wallet address. The response SHALL never deliver signal data without valid payment.

**Validates: Requirements 5.1, 5.2**

### Property 12: Subscription Tier Access Control

*For any* payer with an active subscription tier, access SHALL be granted according to tier rules: "single" grants access to exactly one signal, "hourly" grants access to all signals within a 60-minute rolling window from purchase, and "daily" grants access to all signals within a 24-hour rolling window from purchase. Access outside these windows SHALL require new payment.

**Validates: Requirements 5.4**

### Property 13: Confidence Threshold Signal Filtering

*For any* signal with confidence score C and configured threshold T, the Strategy Publisher SHALL publish the signal if and only if C > T. Negative thresholds result in all signals being published; thresholds above 1.0 result in no signals being published.

**Validates: Requirements 5.6**

### Property 14: Execution Mode Validation

*For any* string value of the EXECUTION_MODE environment variable, the system SHALL accept it if and only if it is exactly one of "legacy", "mcp", or "dual". All other values SHALL be rejected with a configuration error.

**Validates: Requirements 6.1**

### Property 15: Migration Integrity Verification

*For any* source state (JSON files and CSV logs), migrating to the MCP-compatible store and running the integrity check SHALL pass if and only if field counts match and critical values (portfolio balances, last timestamps) are identical between source and destination. Any discrepancy SHALL cause the check to fail.

**Validates: Requirements 6.2**

### Property 16: Migration Rollback on Failure

*For any* state at migration start, if migration encounters an error at any point during transfer, the system SHALL restore the original state files from the backup created at migration start, revert EXECUTION_MODE to "legacy", and the restored state SHALL be byte-identical to the pre-migration state.

**Validates: Requirements 6.6**

### Property 17: Dual-Mode Balance Synchronization

*For any* pair of ETH balances (legacy path vs Agentic Wallet) and pair of USDC balances, if either the ETH or USDC balance differs by more than 1% between the two paths, the system SHALL halt execution. If both are within 1%, execution SHALL continue.

**Validates: Requirements 6.5**

### Property 18: Strategy Allocation Limit Enforcement

*For any* proposed trade amount and current portfolio allocation per strategy, the Risk Manager SHALL reject the trade if executing it would cause any strategy's allocation to exceed its configured maximum (Accumulator: 60%, Bottom Detector: 30%, RSI Divergence: 10%). Trades that keep all allocations within limits SHALL be approved (assuming no other risk constraint is violated).

**Validates: Requirements 7.1**

### Property 19: Daily Loss Halt Trigger

*For any* sequence of realized trade P&L values since 00:00 UTC and a portfolio value measured at 00:00 UTC, if the cumulative realized losses exceed the configured threshold percentage of that portfolio value, the Risk Manager SHALL halt all trading. If losses are within the threshold, trading SHALL remain active.

**Validates: Requirements 7.2**

### Property 20: Gas Cost Skip Decision

*For any* estimated gas cost in ETH, current ETH/USDC price, and configured maximum gas cost in USDC, the Risk Manager SHALL skip the transaction if estimated_gas_eth × eth_price > max_gas_usdc, and SHALL allow it otherwise.

**Validates: Requirements 7.3**

### Property 21: Trade Frequency Anomaly Detection

*For any* 7-day trade history and current 1-hour trade count, if the current hour's count exceeds 3 times the rolling 7-day average hourly trade count, the Risk Manager SHALL flag an anomaly and pause trading. If the count is at or below 3x the average, no anomaly SHALL be flagged.

**Validates: Requirements 7.5**

### Property 22: Audit Trail Append-Only Integrity

*For any* sequence of AuditEntry writes, reading the audit trail SHALL return all entries in the exact order they were written, with no entries modified or deleted. Each new write SHALL only append to the end of the file without altering any previously written bytes.

**Validates: Requirements 7.6**

### Property 23: Halt Enforcement

*For any* sequence of events where a trading halt is active, all trade requests SHALL be rejected until either the halt condition is resolved or the operator manually resumes trading. The halt reason and timestamp SHALL be recorded in the audit trail.

**Validates: Requirements 7.8**

### Property 24: Latency Percentile Calculation

*For any* sequence of latency measurements within a 5-minute rolling window, the calculated p50, p95, and p99 values SHALL equal the correct statistical percentiles of that sequence. Measurements older than 5 minutes SHALL be excluded from the calculation.

**Validates: Requirements 8.3**

### Property 25: Heartbeat Timeout Detection

*For any* agent with a last_heartbeat timestamp and a current observation time, if the difference exceeds 30 seconds, the Agent Coordinator SHALL mark that agent's status as "unresponsive" (error state) and emit a state transition event with reason "heartbeat timeout". If the difference is 30 seconds or less, the agent SHALL remain in its current state.

**Validates: Requirements 8.7**

## Error Handling

### Agentic Wallet Errors

| Error Condition | Handling |
|----------------|----------|
| CDP authentication failure | Exponential backoff retry (5s base, max 5 retries) |
| Session expiry during operation | Pause trading, attempt re-auth |
| Max retries exhausted | Transition to read-only mode, Telegram alert |
| Transaction revert | Log error, record in event log, notify Risk Manager |
| Network timeout | Retry with backoff, skip if exceeds deadline |

### MCP Server Errors

| Error Condition | Handling |
|----------------|----------|
| Invalid API key | 401 response, no key existence leak |
| Rate limit exceeded | 429 response with retry-after seconds |
| Malformed request | 400 response with structured error (code + description) |
| Invalid ERC-8004 identity | 403 response, log rejection reason |
| Internal tool failure | 500 response with error code, log full stack trace |
| Spending policy violation | 403 response identifying violated constraint |

### Agent Coordinator Errors

| Error Condition | Handling |
|----------------|----------|
| Agent heartbeat timeout (30s) | Mark unhealthy, attempt restart (3 attempts) |
| All restart attempts fail | Mark permanently failed, broadcast halt, critical Telegram alert |
| Signal relay timeout (>500ms) | Log latency warning, increment violation counter |
| Conflicting signals | Priority-based resolution (Risk > Bottom > Accumulator) |
| State file corruption | Load last known good state from backup, log warning |

### Risk Manager Errors

| Error Condition | Handling |
|----------------|----------|
| Allocation limit breach | Reject trade, log with current % and limit |
| Daily loss threshold | Halt all trading for remainder of UTC day |
| Gas cost excessive | Skip transaction, re-evaluate next cycle |
| Trade frequency anomaly | Pause trading, require manual acknowledgment |
| ETH reserve low | Halt trading, Telegram alert with balance info |
| Risk confirmation timeout (5s) | Discard signal, log timeout warning |

### Migration Errors

| Error Condition | Handling |
|----------------|----------|
| State file read failure | Abort migration, keep legacy mode |
| Integrity check mismatch | Rollback from backup, revert to legacy, log specific field |
| Pending transaction during switch | Defer switch until tx confirms/fails |
| Dual-mode balance mismatch (>1%) | Halt execution, log discrepancy |

### x402 Payment Errors

| Error Condition | Handling |
|----------------|----------|
| Insufficient funds | HTTP 402 with "insufficient_funds" reason |
| Invalid payment signature | HTTP 402 with "invalid_signature" reason |
| Verification timeout (>30s) | HTTP 402 with "verification_timeout" reason |
| No signal available | HTTP 204 No Content |

## Testing Strategy

### Property-Based Testing

**Library:** [Hypothesis](https://hypothesis.readthedocs.io/) (Python PBT framework)

**Configuration:**
- Minimum 100 iterations per property test
- Each test tagged with: `Feature: base-mcp-agent-integration, Property {N}: {title}`
- Tests located in `tests/test_mcp_agent_properties.py`

**Properties to implement as PBT:**

| Property | Module Under Test | Key Generators |
|----------|------------------|----------------|
| 1: Spending Policy | `src/mcp_agent/wallet.py` | Random amounts (0-10000), random daily histories |
| 2: API Key Validation | `src/mcp_agent/mcp_server.py` | Random strings (0-200 chars) |
| 3: Rate Limiting | `src/mcp_agent/mcp_server.py` | Random timestamp sequences |
| 6: Signal Payload | `src/mcp_agent/coordinator.py` | Random payload fields |
| 7: Conflict Resolution | `src/mcp_agent/coordinator.py` | Random signal sets with varying sources |
| 8: Coordinator State Round-Trip | `src/mcp_agent/coordinator.py` | Random CoordinatorState objects |
| 9: ERC-8004 Metadata | `src/mcp_agent/identity.py` | Random metadata fields |
| 10: Signature Integrity | `src/mcp_agent/identity.py` | Random payloads + key pairs |
| 13: Confidence Filtering | `src/mcp_agent/publisher.py` | Random floats for confidence and threshold |
| 14: Execution Mode | `src/mcp_agent/migration.py` | Random strings |
| 17: Balance Sync | `src/mcp_agent/migration.py` | Random balance pairs |
| 18: Allocation Limits | `src/mcp_agent/risk_agent.py` | Random portfolio states + trade amounts |
| 19: Daily Loss Halt | `src/mcp_agent/risk_agent.py` | Random P&L sequences |
| 20: Gas Cost Skip | `src/mcp_agent/risk_agent.py` | Random gas estimates + prices |
| 21: Frequency Anomaly | `src/mcp_agent/risk_agent.py` | Random 7-day histories + current counts |
| 22: Audit Trail | `src/mcp_agent/risk_agent.py` | Random AuditEntry sequences |
| 24: Latency Percentiles | `src/mcp_agent/observability.py` | Random latency measurement sequences |
| 25: Heartbeat Timeout | `src/mcp_agent/coordinator.py` | Random timestamps |

### Unit Tests (Example-Based)

| Area | Test Focus |
|------|-----------|
| Wallet session lifecycle | Auth success/failure, session expiry, max retries → read-only |
| MCP tool registration | All 6 tools registered and callable |
| Agent restart flow | Exponential backoff timing (10s, 30s, 60s) |
| Risk confirmation timeout | Signal discarded after 5s |
| x402 payment flows | Specific failure types (insufficient funds, invalid sig, timeout) |
| Migration deferral | Pending tx blocks mode switch |
| Batch file compatibility | Same CLI args produce same exit codes |
| Dashboard API schema | /api/bots response matches existing structure |

### Integration Tests

| Area | Test Focus |
|------|-----------|
| CDP Agentic Wallet | Mock CDP API, verify auth + tx submission flow |
| ERC-8004 contract | Mock contract, verify registration + update |
| Agent process lifecycle | Spawn/stop agents, verify heartbeat loop |
| Signal relay latency | Measure end-to-end signal propagation |
| x402 on-chain verification | Mock Base L2, verify payment flow |
| Dual-mode sync | Run both paths, verify state consistency |

### Dependencies

New packages required:
```
coinbase-agentkit>=0.1.0
fastmcp>=2.0.0
hypothesis>=6.100.0
```


