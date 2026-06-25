# Design Document: Trading Decision Agent

## Overview

The Trading Decision Agent is a coordination layer that sits above all existing trading strategies (Regime Detector, Bottom Detector, RSI Divergence, ML Classifier) and produces unified trading decisions (buy/sell/hold) with confidence scoring and intelligent position sizing.

**Key Design Goals:**
- Aggregate signals from 6 independent sources into a single composite score (-1.0 to +1.0)
- Generate actionable decisions with confidence levels and recommended position sizes
- Operate non-intrusively alongside existing strategies by reading their state files
- Support both advisory (notification-only) and active (execution) modes
- Track performance and adaptively adjust signal weights based on historical accuracy

**Integration Approach:**
The agent reads existing state files (`accumulator_state.json`, `bottom_detector_state.json`, etc.) and signal outputs without modifying them. It writes its own decision output to `logs/ai_agent_decision.json` for consumption by the execution layer. This ensures zero disruption to existing strategy operations.

**Technology Stack:**
- Python 3.14 (matching existing project)
- `pydantic` for configuration validation
- `aiohttp` for async HTTP (Telegram, market data)
- `numpy` for numerical computations
- Existing `src.infra.telegram.TelegramNotifier` for notifications
- Existing `src.execution.uniswap_v3.UniswapV3Executor` for trade execution
- `hypothesis` for property-based testing

## Architecture

```mermaid
graph TB
    subgraph Signal Sources
        RD[Regime Detector<br/>src.ai_agent.regime_detector]
        BD_MULTI[Bottom Detector Multi<br/>logs/bottom_detector_state.json]
        BD_MACRO[Bottom Detector Macro<br/>logs/macro_bottom_state.json]
        RSI_DIV[RSI Divergence<br/>src.rsi_divergence.detector]
        ML_CLS[ML Classifier<br/>src.ai_agent.ml_classifier]
        PA[Price Action<br/>candle data analysis]
    end

    subgraph Trading Decision Agent
        SA[Signal Aggregator]
        CSC[Composite Score Calculator]
        DG[Decision Generator]
        PS[Position Sizer]
        TJ[Trade Journal]
        CM[Config Manager]
    end

    subgraph Output
        DJ[logs/ai_agent_decision.json]
        LOG[logs/ai_agent_log.jsonl]
        TG[Telegram Notifications]
        EXEC[Execution Layer<br/>UniswapV3Executor]
    end

    RD --> SA
    BD_MULTI --> SA
    BD_MACRO --> SA
    RSI_DIV --> SA
    ML_CLS --> SA
    PA --> SA

    SA --> CSC
    CSC --> DG
    DG --> PS
    PS --> DJ
    DG --> LOG
    DG --> TG
    DJ --> EXEC
    TJ --> CSC

    CM -.-> SA
    CM -.-> CSC
    CM -.-> DG
    CM -.-> PS
```

### Evaluation Cycle Flow

```mermaid
sequenceDiagram
    participant Scheduler
    participant SA as Signal Aggregator
    participant CSC as Composite Score Calculator
    participant DG as Decision Generator
    participant PS as Position Sizer
    participant TJ as Trade Journal
    participant Out as Output (JSON/Telegram)

    Scheduler->>SA: trigger_evaluation()
    SA->>SA: collect signals (5s timeout)
    SA-->>CSC: SignalBundle
    CSC->>CSC: weighted sum + confluence + bias + conflict
    CSC-->>DG: CompositeScore
    DG->>DG: apply thresholds + cooldowns + overrides
    DG->>PS: calculate_size(decision, confidence)
    PS-->>DG: recommended_size
    DG->>TJ: record_decision()
    DG-->>Out: DecisionOutput
```

### Module Structure

```
src/ai_agent/
├── __init__.py              # existing (extend exports)
├── regime_detector.py       # existing
├── ml_classifier.py         # existing
├── market_data.py           # existing
├── adaptive_tuner.py        # existing
├── decision_agent.py        # NEW: main orchestrator
├── signal_aggregator.py     # NEW: collect & normalize signals
├── composite_scorer.py      # NEW: weighted score calculation
├── decision_generator.py    # NEW: threshold logic & overrides
├── position_sizer.py        # NEW: size calculation
├── trade_journal.py         # NEW: performance tracking
├── config_manager.py        # NEW: JSON config load/reload
├── signal_adapters.py       # NEW: adapters for each signal source
├── models.py                # NEW: shared data models
└── decision_cli.py          # NEW: CLI status command
```

## Components and Interfaces

### 1. Signal Aggregator (`signal_aggregator.py`)

Collects signals from all registered sources, normalizes them to a standard format, and handles timeouts/failures gracefully.

```python
class SignalAggregator:
    """Collect and normalize signals from all registered sources."""

    def __init__(self, config: AgentConfig, adapters: dict[str, SignalAdapter]):
        ...

    async def collect(self, timeout_sec: float = 5.0) -> SignalBundle:
        """Collect latest signal from each source with timeout.
        
        Returns SignalBundle with all available signals, marking
        unavailable sources and using last-known-good values where
        applicable (< 1 hour old).
        """
        ...

    def _normalize(self, source: str, raw: Any) -> NormalizedSignal:
        """Convert source-specific output to standardized format."""
        ...
```

### 2. Signal Adapters (`signal_adapters.py`)

Each adapter knows how to read a specific signal source and convert it to `NormalizedSignal`.

```python
class SignalAdapter(Protocol):
    """Protocol for signal source adapters."""
    source_id: str

    async def fetch(self) -> NormalizedSignal | None:
        """Fetch latest signal. Returns None on failure."""
        ...

class RegimeDetectorAdapter(SignalAdapter):
    """Reads from RegimeDetector instance (in-process)."""
    source_id = "regime_detector"
    ...

class BottomDetectorMultiAdapter(SignalAdapter):
    """Reads from logs/bottom_detector_state.json."""
    source_id = "bottom_detector_multi"
    ...

class BottomDetectorMacroAdapter(SignalAdapter):
    """Reads from logs/macro_bottom_state.json."""
    source_id = "bottom_detector_macro"
    ...

class RSIDivergenceAdapter(SignalAdapter):
    """Reads from RSIDivergenceDetector instance (in-process)."""
    source_id = "rsi_divergence"
    ...

class MLClassifierAdapter(SignalAdapter):
    """Reads from MLRegimeClassifier instance (in-process)."""
    source_id = "ml_classifier"
    ...

class PriceActionAdapter(SignalAdapter):
    """Computes price action signals from candle data."""
    source_id = "price_action"
    ...
```

### 3. Composite Score Calculator (`composite_scorer.py`)

Pure function that computes the weighted composite score from normalized signals.

```python
class CompositeScorer:
    """Calculate composite score from signal bundle."""

    def calculate(
        self,
        bundle: SignalBundle,
        config: AgentConfig,
    ) -> ScoreResult:
        """Compute weighted composite score with adjustments.
        
        Steps:
        1. Weighted sum of signal directions × strengths
        2. Multi-timeframe confluence bonus (+20% if 1H and 4H agree)
        3. Regime bias (+/-0.1 for strong trending)
        4. Conflict penalty (-30% if sources disagree)
        5. Clamp to [-1.0, +1.0]
        
        Returns ScoreResult with breakdown for logging.
        """
        ...
```

### 4. Decision Generator (`decision_generator.py`)

Applies thresholds, cooldowns, and override rules to produce the final decision.

```python
class DecisionGenerator:
    """Generate trading decisions from composite score."""

    def generate(
        self,
        score: ScoreResult,
        state: AgentState,
        portfolio: PortfolioSnapshot,
        config: AgentConfig,
    ) -> DecisionOutput:
        """Generate decision with all business rules applied.
        
        Rules (in order):
        1. Emergency stop check
        2. Cooldown check (suppress to hold)
        3. Threshold comparison (buy/sell/hold)
        4. Position override (no ETH → can't sell, no USDC → can't buy)
        5. Position sizing via PositionSizer
        6. Build reasoning string
        """
        ...
```

### 5. Position Sizer (`position_sizer.py`)

Pure calculation of trade size based on confidence, regime, and portfolio state.

```python
class PositionSizer:
    """Calculate recommended trade size."""

    def calculate(
        self,
        action: str,
        confidence: float,
        regime: str,
        regime_confidence: float,
        portfolio: PortfolioSnapshot,
        config: AgentConfig,
    ) -> SizeResult:
        """Calculate position size as percentage of available balance.
        
        Linear scaling: min_size at threshold, max_size at confidence=1.0.
        Adjustments:
        - VOLATILE regime: -30% size
        - TRENDING_UP + buy: +20% size (capped at max)
        - High exposure (>70%): -50% buy, +25% sell
        - Low exposure (<30%): +25% buy, -50% sell
        - Absolute max: 30% of available balance
        - Absolute min: 10 USDC equivalent
        """
        ...
```

### 6. Trade Journal (`trade_journal.py`)

Append-only CSV logger for decision tracking and performance analysis.

```python
class TradeJournal:
    """Track decisions and outcomes for performance learning."""

    def __init__(self, path: Path = Path("logs/trade_journal.csv")):
        ...

    def record_decision(self, decision: DecisionOutput, signals: SignalBundle) -> str:
        """Record a new decision. Returns unique decision_id."""
        ...

    def record_outcome(self, decision_id: str, outcome: TradeOutcome) -> None:
        """Record 24h outcome for a previous decision."""
        ...

    def get_hit_rate(self, source: str, window_days: int = 30) -> float | None:
        """Calculate rolling hit rate for a signal source."""
        ...

    def get_performance_summary(self) -> PerformanceSummary:
        """Get overall performance metrics."""
        ...
```

### 7. Config Manager (`config_manager.py`)

Handles loading, validation, hot-reload, and default creation of the JSON config.

```python
class ConfigManager:
    """Manage agent configuration with hot-reload support."""

    def __init__(self, path: Path = Path("config/ai_agent_config.json")):
        ...

    def load(self) -> AgentConfig:
        """Load and validate config. Creates default if missing."""
        ...

    def check_reload(self) -> bool:
        """Check if config file changed; reload if valid. Returns True if reloaded."""
        ...

    def _validate(self, raw: dict) -> AgentConfig | None:
        """Validate config values. Returns None if invalid."""
        ...
```

### 8. Decision Agent Orchestrator (`decision_agent.py`)

Main entry point that ties all components together and runs the evaluation loop.

```python
class TradingDecisionAgent:
    """Main orchestrator for the Trading Decision Agent."""

    def __init__(self, config_path: Path | None = None):
        ...

    async def run_loop(self) -> None:
        """Main evaluation loop (runs at configured interval)."""
        ...

    async def evaluate_once(self) -> DecisionOutput:
        """Single evaluation cycle."""
        ...

    async def _check_emergency_stop(self) -> bool:
        """Check if emergency stop is active in any state file."""
        ...

    def get_status(self) -> AgentStatus:
        """Get current agent state for CLI."""
        ...
```

## Data Models

### Core Models (`models.py`)

```python
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class SignalDirection(str, Enum):
    BULLISH = "bullish"
    BEARISH = "bearish"
    NEUTRAL = "neutral"


class TradeAction(str, Enum):
    BUY = "buy"
    SELL = "sell"
    HOLD = "hold"


@dataclass
class NormalizedSignal:
    """Standardized signal from any source."""
    source: str                    # e.g., "regime_detector"
    direction: SignalDirection      # bullish/bearish/neutral
    strength: float                # 0.0 to 1.0
    timeframe: str                 # e.g., "1h", "4h"
    timestamp: int                 # UTC epoch seconds
    raw_data: dict = field(default_factory=dict)
    available: bool = True


@dataclass
class SignalBundle:
    """Collection of all signals for one evaluation cycle."""
    signals: dict[str, NormalizedSignal]  # source_id -> signal
    collected_at: int                      # UTC epoch seconds
    unavailable_sources: list[str] = field(default_factory=list)


@dataclass
class ScoreResult:
    """Result of composite score calculation with breakdown."""
    composite_score: float          # -1.0 to +1.0
    raw_weighted_sum: float         # before adjustments
    confluence_bonus: float         # 0.0 or multiplier applied
    regime_bias: float              # -0.1, 0, or +0.1
    conflict_penalty: float         # 0.0 or reduction applied
    per_source_contribution: dict[str, float] = field(default_factory=dict)


@dataclass
class SizeResult:
    """Result of position size calculation."""
    recommended_pct: float          # percentage of available balance
    recommended_usd: float          # absolute USD value
    base_pct: float                 # before adjustments
    regime_adjustment: float        # multiplier applied
    exposure_adjustment: float      # multiplier applied
    capped: bool = False            # True if hit absolute max
    too_small: bool = False         # True if below minimum


@dataclass
class DecisionOutput:
    """Final trading decision output."""
    action: TradeAction
    confidence: float               # 0.0 to 1.0 (abs of composite_score)
    composite_score: float          # -1.0 to +1.0 (raw)
    recommended_size: float         # percentage of available balance
    recommended_size_usd: float     # absolute USD value
    reasoning: str                  # human-readable, max 500 chars
    timestamp: int                  # UTC epoch seconds
    decision_id: str                # unique identifier
    suppressed_by: Optional[str] = None  # "cooldown", "no_position", etc.


@dataclass
class PortfolioSnapshot:
    """Current portfolio state for decision-making."""
    eth_balance: float
    usdc_balance: float
    eth_price_usd: float
    total_value_usd: float
    exposure_pct: float             # ETH value / total value * 100


@dataclass
class TradeOutcome:
    """24h outcome of a recorded decision."""
    decision_id: str
    price_at_decision: float
    price_after_24h: float
    pct_change: float
    unrealized_pnl_usd: float
    profitable: bool                # price moved in predicted direction


@dataclass
class AgentState:
    """Runtime state of the agent."""
    last_buy_ts: Optional[int] = None
    last_sell_ts: Optional[int] = None
    last_decision: Optional[DecisionOutput] = None
    consecutive_unavailable_cycles: int = 0
    evaluation_count: int = 0
    started_at: Optional[int] = None


@dataclass
class PerformanceSummary:
    """Performance metrics for the agent."""
    total_decisions: int
    buy_count: int
    sell_count: int
    hold_count: int
    overall_hit_rate: float
    hit_rate_per_source: dict[str, float]
    avg_confidence_winners: float
    avg_confidence_losers: float
    best_source: str
    worst_source: str
```

### Configuration Model

```python
@dataclass
class AgentConfig:
    """All configurable parameters for the Trading Decision Agent."""
    # Signal weights (must sum to 1.0)
    signal_weights: dict[str, float] = field(default_factory=lambda: {
        "regime_detector": 0.20,
        "bottom_detector_multi": 0.20,
        "bottom_detector_macro": 0.10,
        "rsi_divergence": 0.20,
        "ml_classifier": 0.15,
        "price_action": 0.15,
    })

    # Confidence thresholds
    buy_threshold: float = 0.6
    sell_threshold: float = 0.6

    # Cooldown periods (seconds)
    buy_cooldown_sec: int = 3600       # 1 hour
    sell_cooldown_sec: int = 7200      # 2 hours

    # Position sizing
    min_size_pct: float = 5.0          # at threshold
    max_size_pct: float = 25.0         # at confidence 1.0
    absolute_max_pct: float = 30.0     # hard cap
    min_trade_usd: float = 10.0        # minimum trade value

    # Regime adjustments
    volatile_size_reduction: float = 0.30    # reduce by 30%
    trending_up_buy_boost: float = 0.20      # increase by 20%

    # Confluence
    confluence_bonus_pct: float = 0.20       # 20% boost

    # Exposure rebalancing
    high_exposure_threshold: float = 70.0
    low_exposure_threshold: float = 30.0
    high_exposure_buy_reduction: float = 0.50
    high_exposure_sell_boost: float = 0.25
    low_exposure_buy_boost: float = 0.25
    low_exposure_sell_reduction: float = 0.50

    # Evaluation
    eval_interval_sec: int = 900       # 15 minutes

    # Performance learning
    weight_reduction_threshold: float = 0.40   # hit rate below 40%
    weight_boost_threshold: float = 0.60       # hit rate above 60%
    weight_reduction_factor: float = 0.50      # reduce by 50%
    weight_boost_factor: float = 0.25          # increase by 25%
    max_weight_multiplier: float = 2.0         # cap at 2x base
```



## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: Composite Score Range Invariant

*For any* valid signal bundle with any combination of signal directions, strengths, weights, confluence bonuses, regime biases, and conflict penalties, the resulting composite score SHALL always be within the range [-1.0, +1.0].

**Validates: Requirements 2.1, 2.2, 2.3, 2.4**

### Property 2: Weight Normalization

*For any* subset of available signal sources (at least one source available), the proportionally adjusted weights SHALL always sum to 1.0 (within floating-point tolerance of ±0.001).

**Validates: Requirements 1.4, 1.5**

### Property 3: Threshold-to-Action Mapping

*For any* composite score value and confidence threshold, the generated action SHALL be "buy" if and only if score > +threshold, "sell" if and only if score < -threshold, and "hold" otherwise (when no overrides or cooldowns apply).

**Validates: Requirements 3.1, 3.2, 3.3**

### Property 4: Cooldown Enforcement

*For any* decision history where the last buy/sell occurred at time T, and the current evaluation time is T + Δ where Δ < cooldown_period, the agent SHALL suppress that action type to "hold" regardless of the composite score value.

**Validates: Requirements 3.5, 3.6**

### Property 5: Portfolio Override Correctness

*For any* portfolio state where ETH balance is zero, a sell decision SHALL be overridden to hold. *For any* portfolio state where USDC balance is below 10, a buy decision SHALL be overridden to hold.

**Validates: Requirements 3.7, 3.8**

### Property 6: Position Size Bounds Invariant

*For any* combination of confidence level, regime state, and portfolio exposure, the recommended position size SHALL never exceed the absolute maximum (30% of available balance) and SHALL trigger a hold override if below the absolute minimum (10 USDC equivalent).

**Validates: Requirements 4.4, 4.5**

### Property 7: Linear Size Scaling

*For any* confidence value between the threshold and 1.0, the base position size (before regime/exposure adjustments) SHALL be a linear interpolation between min_size_pct (at threshold) and max_size_pct (at confidence 1.0). Specifically: size = min_size + (confidence - threshold) / (1.0 - threshold) * (max_size - min_size).

**Validates: Requirements 4.1**

### Property 8: Config Validation Rejects Invalid Configs

*For any* configuration where signal weights do not sum to 1.0 (±0.01), or thresholds are outside [0.0, 1.0], or cooldown periods are negative, the config manager SHALL reject the configuration and retain the previous valid configuration unchanged.

**Validates: Requirements 6.4**

### Property 9: Hit Rate Calculation

*For any* sequence of recorded trade outcomes within a 30-day window, the calculated hit rate for a signal source SHALL equal the count of profitable decisions divided by total decisions for that source (within floating-point tolerance).

**Validates: Requirements 5.3**

### Property 10: Emergency Stop Produces Hold

*For any* agent state where the emergency_stopped flag is active in any monitored state file, the agent SHALL output a "hold" decision regardless of composite score, confidence, or any other signal values.

**Validates: Requirements 7.7**

### Property 11: Signal Normalization Validity

*For any* raw signal from any source adapter, the normalized output SHALL have: direction in {bullish, bearish, neutral}, strength clamped to [0.0, 1.0], a non-empty source identifier, and a valid timestamp (positive integer).

**Validates: Requirements 1.2**

## Error Handling

### Signal Source Failures

| Failure Mode | Handling | Recovery |
|---|---|---|
| Source timeout (>5s) | Mark unavailable, use last-known-good if <1h old | Auto-recover on next successful fetch |
| Source returns error | Mark unavailable, log warning | Same as timeout |
| All sources unavailable | Increment consecutive counter, output hold | Alert at 3 consecutive, pause until recovery |
| Source never responded | Exclude from calculation, adjust weights | No recovery needed (graceful degradation) |

### Configuration Errors

| Error | Handling |
|---|---|
| Config file missing | Create with defaults, log info |
| Invalid JSON syntax | Reject, keep previous config, log error |
| Weights don't sum to 1.0 | Reject entire config, log specific validation failure |
| Threshold out of range | Reject entire config, log specific field |
| Negative cooldown | Reject entire config, log specific field |

### Execution Errors

| Error | Handling |
|---|---|
| Decision file write failure | Retry once, log error, continue evaluation loop |
| Telegram send failure | Log warning, do not block evaluation |
| Trade execution failure (active mode) | Log error, send Telegram alert, do not retry automatically |
| Journal write failure | Log error, continue (non-critical path) |

### State Corruption

- All state files are read with try/except; corrupted JSON falls back to default state
- Trade journal uses atomic writes (write to temp → rename) to prevent partial writes
- Agent state is checkpointed to `logs/ai_agent_state.json` after each cycle

## Testing Strategy

### Property-Based Testing (Hypothesis)

The following correctness properties will be tested using the `hypothesis` library with minimum 100 iterations per property:

| Property | Module Under Test | Generator Strategy |
|---|---|---|
| P1: Score range invariant | `composite_scorer.py` | Random SignalBundles with arbitrary directions/strengths/weights |
| P2: Weight normalization | `signal_aggregator.py` | Random subsets of sources with random base weights |
| P3: Threshold mapping | `decision_generator.py` | Random scores × random thresholds |
| P4: Cooldown enforcement | `decision_generator.py` | Random timestamps × cooldown periods |
| P5: Portfolio overrides | `decision_generator.py` | Random portfolio states × random decisions |
| P6: Size bounds | `position_sizer.py` | Random confidence × regime × exposure combinations |
| P7: Linear scaling | `position_sizer.py` | Random confidence values in [threshold, 1.0] |
| P8: Config validation | `config_manager.py` | Random invalid config dicts |
| P9: Hit rate calculation | `trade_journal.py` | Random sequences of outcomes |
| P10: Emergency stop | `decision_generator.py` | Random states with emergency flag |
| P11: Signal normalization | `signal_adapters.py` | Random raw signals from each source type |

**PBT Library:** `hypothesis` (Python)
**Minimum iterations:** 100 per property
**Tag format:** `# Feature: ai-agent, Property {N}: {title}`

### Unit Tests (Example-Based)

- Signal adapter integration: verify each adapter correctly reads its source format
- Decision output JSON serialization round-trip
- Config file creation with defaults
- Telegram notification formatting
- CLI status output format
- Log entry structure (JSONL format)

### Integration Tests

- End-to-end evaluation cycle with mock signal sources
- Config hot-reload detection
- Atomic CSV write verification
- Advisory vs active mode behavior
- Emergency stop propagation from external state files

### Test File Structure

```
tests/
├── test_ai_agent/
│   ├── test_composite_scorer.py      # P1, P2
│   ├── test_decision_generator.py    # P3, P4, P5, P10
│   ├── test_position_sizer.py        # P6, P7
│   ├── test_config_manager.py        # P8
│   ├── test_trade_journal.py         # P9
│   ├── test_signal_adapters.py       # P11
│   ├── test_signal_aggregator.py     # integration
│   └── test_decision_agent.py        # end-to-end integration
```
