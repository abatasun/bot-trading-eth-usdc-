# Technical Design: Multi-Signal Bottom Detector

## Overview

The Multi-Signal Bottom Detector adds a confluence-based buy signal system to the existing ETH/USDC Base trading bot. It combines four orthogonal market signals — volume accumulation, multi-timeframe RSI divergence, funding rate extremes, and exchange outflows — into a single probability score (0.0–1.0). When the score exceeds a configurable threshold, the detector triggers buys through the existing `accumulator_swing` shallow-buy mechanism, leveraging its established risk management (emergency stop, cooldowns, daily trade limits, minimum trade sizes).

### Design Principles

1. **Pure-function analyzers**: Each signal analyzer is a stateless pure function that accepts data as arguments and returns a `SignalResult`. No I/O inside analyzers.
2. **Separation of concerns**: Data fetching (I/O) is isolated in a dedicated fetcher layer. Analyzers never touch the network.
3. **Integration over replacement**: The detector plugs into the existing swing policy via the shallow-buy interface — it does not replace or modify existing sell/buy logic.
4. **Atomic persistence**: State is written via temp-file-then-replace pattern (same as `accumulator_swing/state_store.py`).
5. **Testability**: All scoring and analysis logic is property-testable with Hypothesis.

### Key Design Decisions

| Decision | Rationale |
|----------|-----------|
| Weighted average (not voting) | Allows continuous signal strength rather than binary on/off; weighted average is bounded by input range, making behavior predictable |
| Hysteresis (entry/exit thresholds) | Prevents rapid on/off toggling when score hovers near threshold |
| Delegate safety to swing policy | Avoids duplicating emergency stop, cooldown, and trade limit logic |
| 4H evaluation cadence | Matches the slowest signal update frequency (funding rates every 8h); 4H is frequent enough to catch bottoms without excessive API calls |
| Pydantic-settings with `BOTTOM_` prefix | Consistent with existing `Settings` pattern; allows per-signal tuning via `.env` |

## Architecture

```mermaid
graph TD
    subgraph "Data Layer (I/O)"
        F1[FundingRateFetcher]
        F2[ExchangeFlowFetcher]
        F3[CandleFetcher - existing]
        CACHE[DataCache]
    end

    subgraph "Analysis Layer (Pure Functions)"
        VA[VolumeAnalyzer]
        MA[MTFRSIAnalyzer]
        FA[FundingRateAnalyzer]
        EA[ExchangeFlowAnalyzer]
    end

    subgraph "Scoring Layer (Pure Function)"
        CS[ConfluenceScorer]
    end

    subgraph "Integration Layer"
        BD[BottomDetector - Orchestrator]
        SP[SwingPolicy - existing]
        SS[StateStore]
        TG[TelegramNotifier - existing]
    end

    subgraph "CLI Layer"
        CLI[bottom_detector_cli.py]
    end

    F1 --> CACHE
    F2 --> CACHE
    F3 --> VA
    F3 --> MA
    CACHE --> FA
    CACHE --> EA

    VA --> CS
    MA --> CS
    FA --> CS
    EA --> CS

    CS --> BD
    BD --> SP
    BD --> SS
    BD --> TG
    CLI --> BD
```

### Module Layout

```
src/
├── bottom_detector/
│   ├── __init__.py
│   ├── models.py          # SignalResult, ConfluenceResult, DetectorState
│   ├── config.py          # BottomDetectorSettings (pydantic-settings)
│   ├── analyzers/
│   │   ├── __init__.py
│   │   ├── volume.py      # VolumeAnalyzer (pure)
│   │   ├── mtf_rsi.py     # MTFRSIAnalyzer (pure)
│   │   ├── funding.py     # FundingRateAnalyzer (pure)
│   │   └── exchange_flow.py  # ExchangeFlowAnalyzer (pure)
│   ├── scorer.py          # ConfluenceScorer (pure)
│   ├── serialization.py   # JSON serialize/deserialize for ConfluenceResult
│   ├── fetchers/
│   │   ├── __init__.py
│   │   ├── funding_rate.py   # Binance/Bybit funding rate fetcher
│   │   └── exchange_flow.py  # On-chain analytics API fetcher
│   ├── integration.py     # SwingPolicyBridge - connects to accumulator_swing
│   ├── state_store.py     # Atomic JSON state persistence
│   ├── detector.py        # BottomDetector orchestrator
│   └── notifier.py        # Telegram notification logic
├── bottom_detector_cli.py  # CLI entry point (run/tick/status/backtest)
```

## Components and Interfaces

### SignalResult (Data Model)

```python
@dataclass
class SignalResult:
    signal_type: str          # "volume", "mtf_rsi", "funding_rate", "exchange_flow"
    strength: float           # 0.0 to 1.0
    available: bool           # True if signal could be computed
    status: str               # "ok", "insufficient_data", "unavailable", etc.
    timestamp: int            # Unix timestamp of evaluation
    metadata: dict            # Signal-specific details
```

### VolumeAnalyzer

```python
def analyze_volume(
    candles: list[Candle],
    *,
    volume_ma_period: int = 20,
    price_range_period: int = 100,
    volume_threshold: float = 2.0,
    volume_max_ratio: float = 5.0,
    price_percentile_max: float = 0.25,
) -> SignalResult:
    """Pure function. No I/O. Returns SignalResult with volume accumulation signal."""
```

**Logic:**
1. Validate inputs (>= 100 bars, positive prices, non-negative volume, max_ratio > threshold)
2. Compute 20-period volume MA and current volume ratio
3. Compute price percentile: `(close - low_100) / (high_100 - low_100)`
4. If volume_ratio >= threshold AND price_percentile <= price_percentile_max:
   - strength = `min(1.0, (volume_ratio - threshold) / (max_ratio - threshold))`
5. Otherwise: strength = 0.0

### MTFRSIAnalyzer

```python
def analyze_mtf_rsi(
    candles_4h: list[Candle],
    *,
    rsi_period: int = 14,
    pivot_bars_4h: int = 5,
    pivot_bars_daily: int = 3,
    pivot_bars_weekly: int = 2,
    alignment_window_days: int = 3,
    min_bars_4h: int = 50,
    min_bars_daily: int = 30,
    min_bars_weekly: int = 20,
    eval_timestamp: int,
) -> SignalResult:
    """Pure function. Resamples 4H to daily/weekly internally."""
```

**Logic:**
1. Resample 4H candles to daily (UTC day boundaries) and weekly (Monday-start)
2. For each timeframe with sufficient data, detect RSI bullish divergence using pivot-based comparison (price lower-low, RSI higher-low)
3. Count confirming timeframes within alignment window
4. Signal strength: 0 TF = 0.0, 1 TF = 0.3, 2 TF = 0.6, 3 TF = 1.0

### FundingRateAnalyzer

```python
@dataclass
class FundingRateEntry:
    timestamp: int    # Unix timestamp
    rate: float       # e.g., -0.0001 = -0.01%

def analyze_funding_rate(
    rates: list[FundingRateEntry],
    *,
    eval_timestamp: int,
    threshold: float = -0.0001,      # -0.01%
    extreme_rate: float = -0.001,    # -0.1%
    staleness_hours: float = 9.0,
    consecutive_count: int = 3,
    consecutive_max_gap_hours: float = 9.0,
) -> SignalResult:
    """Pure function. No I/O."""
```

**Logic:**
1. Find most recent entry by timestamp
2. If empty or stale (> staleness_hours from eval_timestamp): unavailable
3. If rate >= threshold: strength = 0.0
4. strength = `min(1.0, (threshold - rate) / (threshold - extreme_rate))`
5. If 3+ consecutive negative rates (each spaced <= 9h): strength *= 1.5, cap at 1.0

### ExchangeFlowAnalyzer

```python
@dataclass
class FlowEntry:
    timestamp: int    # Unix timestamp
    net_flow: float   # Positive = inflow, negative = outflow (ETH)

def analyze_exchange_flow(
    flows: list[FlowEntry],
    *,
    eval_timestamp: int,
    threshold_eth: float = 10_000.0,
    max_outflow_eth: float = 50_000.0,
    staleness_hours: float = 25.0,
    min_data_points: int = 24,
    min_span_hours: float = 20.0,
    consecutive_days_for_multiplier: int = 3,
) -> SignalResult:
    """Pure function. No I/O."""
```

**Logic:**
1. Validate data availability (non-empty, recent enough, sufficient points/span)
2. Compute 24h net flow (sum of entries within last 24h UTC window)
3. If net flow >= 0 or |net_flow| < threshold: strength = 0.0
4. strength = `min(1.0, (|net_flow| - threshold) / (max_outflow - threshold))`
5. If net flow negative for 3+ consecutive UTC days: strength *= 1.3, cap at 1.0

### ConfluenceScorer

```python
@dataclass
class ScorerConfig:
    weight_volume: float = 0.25
    weight_mtf_rsi: float = 0.35
    weight_funding_rate: float = 0.20
    weight_exchange_flow: float = 0.20

@dataclass
class ConfluenceResult:
    score: float                    # 0.0 to 1.0
    status: str                     # "ok", "no_data", "zero_weights"
    signal_strengths: dict[str, float]
    signal_available: dict[str, bool]
    effective_weights: dict[str, float]
    excluded_signals: list[str]
    timestamp: int

def compute_confluence(
    signals: dict[str, SignalResult],
    config: ScorerConfig,
) -> ConfluenceResult:
    """Pure function. Computes weighted average of available signals."""
```

**Logic:**
1. Validate weights (all >= 0, raise ValueError if negative)
2. Filter to available signals only
3. If no available signals: return score=0.0, status="no_data"
4. Compute weighted sum / sum of weights for available signals
5. If sum of weights for available signals = 0: return score=0.0, status="zero_weights"
6. Return score with metadata

### BottomDetector (Orchestrator)

```python
class BottomDetector:
    def __init__(self, config: BottomDetectorSettings, state: DetectorState):
        ...

    async def evaluate(
        self,
        candles_4h: list[Candle],
        funding_rates: list[FundingRateEntry] | None,
        exchange_flows: list[FlowEntry] | None,
        eval_timestamp: int,
    ) -> ConfluenceResult:
        """Run all analyzers and compute confluence score."""

    def should_buy(self, result: ConfluenceResult) -> bool:
        """Hysteresis logic: True if score > entry_threshold (or still active above exit)."""

    def compute_tranche_size(self, result: ConfluenceResult, usdc_balance: float) -> float:
        """shallow_tranche_pct × score × usdc_balance, subject to min_trade_usd."""
```

### SwingPolicyBridge (Integration)

```python
class SwingPolicyBridge:
    """Bridges BottomDetector recommendations to the existing swing policy."""

    def submit_buy_recommendation(
        self,
        confluence_result: ConfluenceResult,
        swing_state: SwingPolicyState,
        swing_config: SwingPolicyConfig,
        usdc_balance: float,
        equity_usd: float,
    ) -> SwingDecision:
        """
        Checks swing policy safety guards (emergency stop, cooldown, daily limit)
        then returns a SwingDecision with action=BUY if all guards pass.
        """
```

This bridge does NOT bypass any existing safety logic. It constructs a shallow-buy request and lets the swing policy state machine validate it.

## Data Models

### DetectorState (Persisted)

```python
@dataclass
class DetectorState:
    last_eval_timestamp: int | None = None
    confluence_score: float = 0.0
    signal_active: dict[str, bool] = field(default_factory=dict)
    is_buy_active: bool = False          # True while score > exit_threshold after crossing entry
    last_buy_recommendation_ts: int | None = None
    last_notification_ts: int | None = None  # For Telegram dedup
```

**JSON schema (persisted to `logs/bottom_detector_state.json`):**

```json
{
  "version": 1,
  "last_eval_timestamp": 1700000000,
  "confluence_score": 0.72,
  "signal_active": {
    "volume": true,
    "mtf_rsi": true,
    "funding_rate": false,
    "exchange_flow": true
  },
  "is_buy_active": true,
  "last_buy_recommendation_ts": 1700000000,
  "last_notification_ts": 1700000000,
  "updated_at": "2024-01-15T08:00:00Z"
}
```

### BottomDetectorSettings (Configuration)

```python
class BottomDetectorSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="BOTTOM_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Thresholds
    confluence_threshold: float = 0.65    # Entry threshold
    exit_threshold: float = 0.30          # Exit threshold (must be < confluence_threshold)

    # Weights
    weight_volume: float = 0.25
    weight_mtf_rsi: float = 0.35
    weight_funding_rate: float = 0.20
    weight_exchange_flow: float = 0.20

    # Volume analyzer
    vol_ma_period: int = 20
    vol_range_period: int = 100
    vol_threshold: float = 2.0
    vol_max_ratio: float = 5.0
    vol_price_percentile_max: float = 0.25

    # Funding rate analyzer
    fund_threshold: float = -0.0001
    fund_extreme_rate: float = -0.001
    fund_staleness_hours: float = 9.0

    # Exchange flow analyzer
    flow_threshold_eth: float = 10_000.0
    flow_max_outflow_eth: float = 50_000.0
    flow_staleness_hours: float = 25.0

    # MTF RSI analyzer
    mtf_alignment_window_days: int = 3

    # Data sources
    flow_api: str = ""  # BOTTOM_FLOW_API env var

    # Integration
    shallow_tranche_pct: float = 0.20

    # Validators
    @model_validator(mode="after")
    def _validate_thresholds(self) -> "BottomDetectorSettings":
        if self.exit_threshold >= self.confluence_threshold:
            raise ValueError(
                f"exit_threshold ({self.exit_threshold}) must be strictly less than "
                f"confluence_threshold ({self.confluence_threshold})"
            )
        return self

    @model_validator(mode="after")
    def _validate_weights(self) -> "BottomDetectorSettings":
        weights = [self.weight_volume, self.weight_mtf_rsi,
                   self.weight_funding_rate, self.weight_exchange_flow]
        if any(w < 0 for w in weights):
            raise ValueError("All signal weights must be non-negative")
        if sum(weights) == 0:
            raise ValueError("At least one signal weight must be greater than zero")
        return self
```

### ConfluenceResult Serialization Schema

```python
# Serialized JSON structure
{
    "score": 0.72,
    "timestamp": "2024-01-15T08:00:00.000Z",  # ISO 8601 UTC with ms
    "signal_strengths": {
        "volume": 0.85,
        "mtf_rsi": 0.60,
        "funding_rate": 0.0,
        "exchange_flow": 0.45
    },
    "signal_statuses": {
        "volume": "available",
        "mtf_rsi": "available",
        "funding_rate": "unavailable",
        "exchange_flow": "available"
    },
    "effective_weights": {
        "volume": 0.3125,
        "mtf_rsi": 0.4375,
        "exchange_flow": 0.25
    },
    "metadata": {
        "excluded_signals": ["funding_rate"],
        "exclusion_reasons": {"funding_rate": "data_unavailable"}
    }
}
```


## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: Volume Analyzer Signal Strength Correctness

*For any* valid candle array (100+ bars, positive prices, non-negative volume) and valid configuration (max_ratio > threshold), the Volume_Analyzer SHALL produce a signal strength in [0.0, 1.0] that equals `min(1.0, (volume_ratio - threshold) / (max_ratio - threshold))` when volume_ratio >= threshold AND price is in the lower percentile, and 0.0 otherwise. The result SHALL be identical regardless of timestamp spacing (timeframe agnostic).

**Validates: Requirements 1.1, 1.2, 1.4, 1.6**

### Property 2: MTF RSI Signal Strength Mapping

*For any* set of confirming timeframe counts (0, 1, 2, or 3), the MTF_RSI_Analyzer SHALL produce signal strength exactly matching the defined mapping: 0 timeframes = 0.0, 1 timeframe = 0.3, 2 timeframes = 0.6, 3 timeframes = 1.0.

**Validates: Requirements 2.2, 2.3, 2.8**

### Property 3: MTF RSI Determinism

*For any* valid candle array (each bar has open, high, low, close > 0; high >= low; volume >= 0; at least 50 bars), running the MTF_RSI_Analyzer twice on the same input SHALL produce identical SignalResult values.

**Validates: Requirements 2.7**

### Property 4: MTF RSI Resampling Invariants

*For any* valid 4H candle array, resampling to daily candles SHALL produce daily bars where: daily high = max of constituent 4H highs, daily low = min of constituent 4H lows, daily volume = sum of constituent 4H volumes, daily open = first 4H open of the day, daily close = last 4H close of the day.

**Validates: Requirements 2.6**

### Property 5: Funding Rate Signal Strength Correctness

*For any* non-empty list of funding rate entries where the most recent entry is within staleness window and has rate < threshold, the signal strength SHALL equal `min(1.0, (threshold - rate) / (threshold - extreme_rate))`, with a 1.5x multiplier (capped at 1.0) applied when 3+ consecutive negative entries exist. When rate >= threshold, strength SHALL be 0.0.

**Validates: Requirements 3.1, 3.2, 3.3, 3.6**

### Property 6: Exchange Flow Signal Strength Correctness

*For any* valid flow data list (>= 24 points, >= 20h span, most recent within 25h), when 24h net flow is negative and |net_flow| > threshold, signal strength SHALL equal `min(1.0, (|net_flow| - threshold) / (max_outflow - threshold))`, with a 1.3x multiplier (capped at 1.0) when net flow is negative for 3+ consecutive UTC days. When net flow >= 0 or |net_flow| <= threshold, strength SHALL be 0.0.

**Validates: Requirements 4.1, 4.2, 4.3**

### Property 7: Confluence Score Output Range

*For any* valid inputs where each signal strength is in [0.0, 1.0] and all weights are non-negative, the Confluence_Scorer SHALL produce a score in the range [0.0, 1.0] inclusive.

**Validates: Requirements 5.2**

### Property 8: Confluence Score Bounded by Input Range

*For any* valid inputs where all signals are available and at least one weight is > 0, the Confluence_Scorer SHALL produce a score satisfying `min(strengths) <= score <= max(strengths)`.

**Validates: Requirements 5.8**

### Property 9: Confluence Score Excludes Unavailable Signals

*For any* set of signal inputs where some signals are marked unavailable, the Confluence_Scorer SHALL compute the score using only available signals' strengths and weights, producing the same result as if the unavailable signals were never provided.

**Validates: Requirements 5.3**

### Property 10: Confluence Score Determinism

*For any* valid inputs, invoking the Confluence_Scorer twice with the same inputs SHALL produce bit-identical results.

**Validates: Requirements 5.9**

### Property 11: Serialization Round-Trip

*For any* valid ConfluenceResult (score in [0.0, 1.0], strengths in [0.0, 1.0], weights non-negative), serializing to JSON and then deserializing SHALL produce an object equal to the original, with all float fields matching to at least 10 decimal digits and all string/list fields matching exactly.

**Validates: Requirements 6.3**

### Property 12: Deserialization Ignores Unknown Fields

*For any* valid serialized ConfluenceResult JSON with arbitrary additional fields inserted, deserialization SHALL succeed and produce the correct ConfluenceResult without raising an error.

**Validates: Requirements 6.5**

### Property 13: Hysteresis State Machine

*For any* sequence of Confluence_Scores, the buy-active state SHALL transition to True only when score crosses above entry_threshold, and SHALL transition to False only when score drops below exit_threshold. While score is between exit_threshold and entry_threshold, the buy-active state SHALL remain unchanged from its previous value.

**Validates: Requirements 7.1, 7.3**

### Property 14: No Sells Invariant

*For any* input (any Confluence_Score, any signal combination, any state), the Bottom_Detector SHALL never emit a sell action or modify existing swing policy sell logic.

**Validates: Requirements 7.5**

### Property 15: Emergency Stop Suppresses All Recommendations

*For any* Confluence_Score (including 1.0) and any signal combination, when the swing policy state has `emergency_stopped=True`, the Bottom_Detector SHALL emit zero buy recommendations.

**Validates: Requirements 7.6**

### Property 16: State Persistence Round-Trip

*For any* valid DetectorState object, saving to JSON and loading back SHALL produce an equivalent state object with all fields preserved.

**Validates: Requirements 9.2**

### Property 17: Weight Normalization

*For any* weight configuration where the sum of weights is non-zero, the effective weights used in scoring SHALL each equal `weight_i / sum(weights)`, and the sum of effective weights SHALL equal 1.0 (within floating-point tolerance).

**Validates: Requirements 10.6**

### Property 18: Zero-Input Property

*For any* valid weight configuration (at least one weight > 0), when all signal strengths are 0.0, the Confluence_Scorer SHALL produce a score of exactly 0.0.

**Validates: Requirements 13.1**

### Property 19: Max-Input Property

*For any* valid weight configuration (at least one weight > 0), when all signal strengths are 1.0, the Confluence_Scorer SHALL produce a score of exactly 1.0.

**Validates: Requirements 13.2**

### Property 20: Monotonicity

*For any* valid weight configuration and signal inputs, increasing any single signal's strength while keeping others constant SHALL NOT decrease the Confluence_Score.

**Validates: Requirements 13.3**

### Property 21: Zero-Exclusion Property

*For any* valid inputs where at least one signal has strength 0.0, excluding that signal (marking it unavailable) SHALL NOT decrease the Confluence_Score.

**Validates: Requirements 13.4**

### Property 22: Single-Signal Identity

*For any* valid input where exactly one signal is available, the Confluence_Scorer SHALL produce a score equal to that signal's strength, regardless of the weight assigned to it.

**Validates: Requirements 13.5**

## Error Handling

### Analyzer Errors

| Condition | Behavior |
|-----------|----------|
| Insufficient candle data (< required bars) | Return SignalResult with strength=0.0, status="insufficient_data" |
| Invalid candle data (non-positive prices, negative volume) | Return SignalResult with strength=0.0, status="invalid_data" |
| Invalid configuration (max_ratio <= threshold) | Return SignalResult with strength=0.0, status="invalid_config" |
| Flat market (zero price range) | Return SignalResult with strength=0.0, status="flat_market" |

### Fetcher Errors

| Condition | Behavior |
|-----------|----------|
| Primary API timeout (> 15s) | Try fallback source |
| All sources exhausted | Mark signal as unavailable, proceed with remaining signals |
| Invalid response (rate outside [-0.1, 0.1]) | Mark signal as unavailable |
| Cached data expired + fresh fetch fails | Mark signal as unavailable (never use stale data) |

### State Persistence Errors

| Condition | Behavior |
|-----------|----------|
| State file missing or invalid JSON | Start with fresh state, perform immediate evaluation |
| Filesystem write error (disk full, permissions) | Log error, retain state in memory, retry next cycle |
| Atomic write interrupted | Temp file left behind; next write creates new temp file |

### Configuration Errors

| Condition | Behavior |
|-----------|----------|
| Value outside valid range | Exit with non-zero code, error message identifying variable |
| Unparseable value | Exit with non-zero code, error message with variable name and value |
| exit_threshold >= confluence_threshold | Exit with specific error message |
| All weights = 0 | Exit with specific error message |
| Negative weight | Raise ValueError at config construction time |

### Notification Errors

| Condition | Behavior |
|-----------|----------|
| Telegram credentials missing | Log warning at startup, operate without notifications |
| Telegram send fails (network/HTTP error) | Log warning, continue normal operation, no retry |

## Testing Strategy

### Property-Based Tests (Hypothesis)

The project already uses Hypothesis for property-based testing (see `tests/test_detector_properties.py`). The new module will follow the same patterns.

**Library:** `hypothesis` (already in project dependencies)
**Minimum iterations:** 100 per property (configured via `@settings(max_examples=100)`)
**Tag format:** Comment referencing design property, e.g., `# Feature: multi-signal-bottom-detector, Property 1: Volume Analyzer Signal Strength Correctness`

**Test file structure:**
```
tests/
├── test_bottom_detector_properties.py    # Properties 1-22 (pure function tests)
├── test_bottom_detector_unit.py          # Example-based unit tests
└── test_bottom_detector_integration.py   # Integration tests (mocked I/O)
```

**Property tests cover:**
- All 22 correctness properties defined above
- Each property implemented as a single Hypothesis test with `@given` decorator
- Custom strategies for generating valid candle arrays, funding rate lists, flow data, and weight configurations
- Reuse of existing `valid_candle_array` strategy pattern from `test_detector_properties.py`

### Unit Tests (Example-Based)

Unit tests cover specific examples, edge cases, and error conditions:

- **Edge cases:** Insufficient data, invalid inputs, flat markets, stale data, empty lists
- **Configuration validation:** Invalid ranges, negative weights, threshold ordering
- **Signal strength boundaries:** Exact 0.0 and 1.0 outputs at boundary conditions
- **Hysteresis transitions:** Specific score sequences testing state transitions
- **Serialization errors:** Malformed JSON, missing fields, type mismatches

### Integration Tests (Mocked I/O)

Integration tests verify the full pipeline with mocked external dependencies:

- **Data fetching:** Mocked HTTP responses for Binance, Bybit, CryptoQuant APIs
- **Timeout/fallback:** Verify primary→fallback behavior with simulated timeouts
- **Caching:** Verify cache hit/miss/expiry behavior
- **CLI commands:** Run `tick`, `status`, `backtest` subcommands with fixture data
- **Swing policy integration:** Verify safety guards are applied (emergency stop, cooldowns)
- **Telegram notifications:** Verify deduplication (only notify on threshold crossing)
- **State persistence:** Verify atomic write, load-after-crash, fresh-start scenarios

### Backtest Validation

The `backtest` subcommand provides empirical validation:
- Run confluence scoring on historical data
- Report buy signal count, average score at signal time
- Measure overlap with actual price bottoms (within 5% of 7-day rolling low)
- Compare against existing swing policy buy signals for complementarity analysis
