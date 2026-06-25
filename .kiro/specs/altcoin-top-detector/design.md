# Technical Design: Altcoin Top Detector

## Overview

The Altcoin Top Detector is the inverse complement of the existing Multi-Asset Bottom Detector. It monitors 11 altcoins (ETH, BTC, SOL, XRP, DOGE, XLM, AVAX, NEAR, SUI, LTC, TRX) for overbought/overextended conditions and produces a confluence score (0.0–1.0) indicating the probability of a local top. When the score exceeds a configurable threshold, the detector sends Telegram alerts recommending "POTENTIAL TOP" action (take profit / reduce position).

The detector uses five signal analyzers — RSI Overbought, EMA Overextension, Funding Rate Positive, Bearish Divergence, and Bollinger Band Upper Breach — combined via weighted average into a single confluence score. It runs on 4H UTC boundaries, reuses existing Binance fetchers, and follows the same architectural patterns as the Bottom Detector.

### Design Principles

1. **Pure-function analyzers**: Each signal analyzer is a stateless pure function that accepts data and configuration as arguments and returns a `SignalResult`. No I/O inside analyzers.
2. **Mirror architecture**: Follows the same module layout, data models, and patterns as `src/bottom_detector/` for codebase consistency.
3. **Reuse over duplication**: Reuses existing Binance candle fetcher and funding rate fetcher from `src/bottom_detector/fetchers/`.
4. **Atomic persistence**: State is written via temp-file-then-rename pattern (same as Bottom Detector).
5. **Testability**: All scoring and analysis logic is property-testable with Hypothesis.
6. **Independent per-asset evaluation**: Failure on one asset does not block others.

### Key Design Decisions

| Decision | Rationale |
|----------|-----------|
| Weighted average scoring (not voting) | Continuous signal strength; bounded by input range; consistent with Bottom Detector |
| Hysteresis (entry/exit thresholds) | Prevents rapid alert toggling when score hovers near threshold |
| Inverted signal logic vs Bottom Detector | RSI >70 instead of divergence, price above EMA instead of below, positive funding instead of negative |
| Reuse existing fetchers | Binance candle and funding rate fetchers are symbol-parameterized; no duplication needed |
| Separate `src/top_detector/` module | Clean separation; independent deployment; no coupling to Bottom Detector's buy logic |
| `TOP_` env prefix | Avoids collision with `BOTTOM_` prefix; allows both detectors to run simultaneously |
| No buy/sell execution | Top Detector is alert-only; operator decides action manually |

## Architecture

```mermaid
graph TD
    subgraph "Data Layer (I/O - Reused)"
        F1[BinanceCandleFetcher - existing]
        F2[FundingRateFetcher - existing]
    end

    subgraph "Analysis Layer (Pure Functions)"
        RSI[RSIOverboughtAnalyzer]
        EMA[EMAOverextensionAnalyzer]
        FR[FundingRatePositiveAnalyzer]
        BD[BearishDivergenceAnalyzer]
        BB[BollingerBandAnalyzer]
    end

    subgraph "Scoring Layer (Pure Function)"
        CS[ConfluenceScorer]
    end

    subgraph "Orchestration Layer"
        TD[TopDetector - Orchestrator]
        MAD[MultiAssetTopDetector]
        SS[StateStore - per asset]
        TG[TelegramNotifier - per asset]
    end

    subgraph "CLI Layer"
        CLI[top_detector_cli.py]
    end

    F1 --> RSI
    F1 --> EMA
    F1 --> BD
    F1 --> BB
    F2 --> FR

    RSI --> CS
    EMA --> CS
    FR --> CS
    BD --> CS
    BB --> CS

    CS --> TD
    TD --> MAD
    MAD --> SS
    MAD --> TG
    CLI --> MAD
```

### Module Layout

```
src/
├── top_detector/
│   ├── __init__.py
│   ├── models.py              # TopDetectorState, TopScorerConfig (reuses SignalResult from bottom_detector)
│   ├── config.py              # TopDetectorSettings (pydantic-settings, TOP_ prefix)
│   ├── analyzers/
│   │   ├── __init__.py
│   │   ├── rsi_overbought.py  # RSI overbought multi-timeframe (pure)
│   │   ├── ema_overextension.py  # EMA overextension (pure)
│   │   ├── funding_positive.py   # Funding rate positive extreme (pure)
│   │   ├── bearish_divergence.py # Bearish divergence detection (pure)
│   │   └── bollinger_band.py     # Bollinger Band upper breach (pure)
│   ├── scorer.py              # ConfluenceScorer (pure) - same logic as bottom_detector
│   ├── state_store.py         # Atomic JSON state persistence per-asset
│   ├── detector.py            # TopDetector orchestrator (single asset)
│   └── notifier.py            # Telegram notification with per-asset dedup
├── top_detector_cli.py        # CLI entry point (tick/run/status)
```

## Components and Interfaces

### RSI Overbought Analyzer

```python
def analyze_rsi_overbought(
    candles_4h: list[dict[str, Any]],
    *,
    rsi_period: int = 14,
    threshold_4h: float = 70.0,
    threshold_daily: float = 75.0,
    threshold_weekly: float = 80.0,
    min_bars_4h: int = 50,
) -> SignalResult:
    """Pure function. Detects RSI overbought on 4H, Daily, Weekly timeframes.

    Resamples 4H candles to Daily (UTC day boundaries) and Weekly (Monday-start).
    Counts how many timeframes have RSI above their respective thresholds.
    Signal strength: 0 TF = 0.0, 1 TF = 0.3, 2 TF = 0.6, 3 TF = 1.0.
    """
```

**Logic:**
1. Validate inputs (>= 50 bars, positive prices)
2. Compute RSI(14) on 4H candles using Wilder smoothing
3. Resample 4H to Daily (UTC day boundaries) and Weekly (Monday-start)
4. Compute RSI(14) on Daily and Weekly candles
5. Count timeframes where latest RSI exceeds threshold
6. Map count to strength: {0: 0.0, 1: 0.3, 2: 0.6, 3: 1.0}

### EMA Overextension Analyzer

```python
def analyze_ema_overextension(
    candles_4h: list[dict[str, Any]],
    *,
    ema_period: int = 50,
    min_threshold_pct: float = 8.0,
    max_threshold_pct: float = 20.0,
    min_bars: int = 60,
) -> SignalResult:
    """Pure function. Measures how far price is above EMA50.

    Overextension = (close - ema50) / ema50 * 100.
    Strength = 0.0 if below min_threshold.
    Strength = linear scale from 0.0 to 1.0 between min and max thresholds.
    """
```

**Logic:**
1. Validate inputs (>= 60 bars, positive prices)
2. Compute EMA50 on close prices
3. Calculate overextension_pct = (close - ema50) / ema50 * 100
4. If overextension_pct <= 0 (price below EMA): strength = 0.0
5. If overextension_pct < min_threshold: strength = 0.0
6. Else: strength = min(1.0, (overextension_pct - min_threshold) / (max_threshold - min_threshold))

### Funding Rate Positive Analyzer

```python
def analyze_funding_rate_positive(
    rates: list[FundingRateEntry],
    *,
    eval_timestamp: int,
    threshold: float = 0.0001,       # +0.01% (trigger level)
    extreme_rate: float = 0.001,     # +0.1% (saturation level)
    staleness_hours: float = 9.0,
    consecutive_count: int = 3,
    consecutive_max_gap_hours: float = 9.0,
) -> SignalResult:
    """Pure function. Detects extremely positive funding rates (overleveraged longs).

    Mirror of bottom_detector's funding analyzer but for positive extremes.
    """
```

**Logic:**
1. Handle empty list → unavailable
2. Find most recent entry by timestamp
3. Check staleness (> staleness_hours from eval_timestamp → unavailable)
4. If rate <= threshold: strength = 0.0
5. strength = min(1.0, (rate - threshold) / (extreme_rate - threshold))
6. If 3+ consecutive positive rates (each spaced <= 9h): strength *= 1.5, cap at 1.0

### Bearish Divergence Analyzer

```python
def analyze_bearish_divergence(
    candles_4h: list[dict[str, Any]],
    *,
    rsi_period: int = 14,
    pivot_lookback: int = 5,
    divergence_window: int = 20,
    max_rsi_decline: float = 15.0,
    min_bars: int = 50,
) -> SignalResult:
    """Pure function. Detects bearish divergence (price higher high + RSI lower high).

    Also checks volume divergence for a 1.3x multiplier.
    """
```

**Logic:**
1. Validate inputs (>= 50 bars, positive prices)
2. Compute RSI(14) on close prices
3. Find pivot highs in price (swing highs using pivot_lookback bars on each side)
4. Find pivot highs in RSI
5. Check if most recent two price pivot highs form a higher high
6. Check if corresponding RSI pivot highs form a lower high (bearish divergence)
7. If divergence detected within window:
   - rsi_decline = rsi_at_older_high - rsi_at_newer_high
   - strength = min(1.0, rsi_decline / max_rsi_decline)
8. Volume divergence check: if newer price high has lower volume than older high → strength *= 1.3, cap at 1.0
9. If no divergence: strength = 0.0

### Bollinger Band Analyzer

```python
def analyze_bollinger_band(
    candles_4h: list[dict[str, Any]],
    *,
    period: int = 20,
    std_multiplier: float = 2.0,
    breach_scale: float = 0.5,
    min_bars: int = 30,
) -> SignalResult:
    """Pure function. Detects upper Bollinger Band breach.

    Strength = 0.0 when close <= upper band.
    Strength = min(1.0, (close - upper_band) / (band_width * breach_scale)) when above.
    """
```

**Logic:**
1. Validate inputs (>= 30 bars, positive prices)
2. Compute 20-period SMA and standard deviation of close prices
3. upper_band = sma + std_multiplier * std_dev
4. band_width = 2 * std_multiplier * std_dev (full width)
5. If std_dev == 0 (flat market): strength = 0.0, status = "flat_market"
6. If close <= upper_band: strength = 0.0
7. Else: strength = min(1.0, (close - upper_band) / (band_width * breach_scale))

### Confluence Scorer

```python
def compute_top_confluence(
    signals: dict[str, SignalResult],
    config: TopScorerConfig,
) -> ConfluenceResult:
    """Pure function. Computes weighted average of available signals.

    Same algorithm as bottom_detector/scorer.py but with 5 signal types
    and TOP_ weight configuration.
    """
```

**Logic:** Identical to Bottom Detector's `compute_confluence`:
1. Validate weights (all >= 0)
2. Filter to available signals only
3. If no available signals: score = 0.0, status = "no_data"
4. Compute weighted sum / sum of available weights
5. If sum of available weights = 0: score = 0.0, status = "zero_weights"
6. Return score with effective weights and metadata

### TopDetector (Single-Asset Orchestrator)

```python
class TopDetector:
    def __init__(self, config: TopDetectorSettings, state: TopDetectorState):
        ...

    def evaluate(
        self,
        candles_4h: list[dict[str, Any]],
        funding_rates: list[FundingRateEntry] | None,
        eval_timestamp: int,
    ) -> ConfluenceResult:
        """Run all 5 analyzers and compute confluence score."""

    def is_alert_triggered(self, result: ConfluenceResult) -> bool:
        """Hysteresis: True if score > alert_threshold (or still active above exit)."""
```

### MultiAssetTopDetector (Multi-Asset Orchestrator)

```python
class MultiAssetTopDetector:
    def __init__(self, config: TopDetectorSettings, assets: list[str]):
        ...

    async def evaluate_all(self, session: aiohttp.ClientSession) -> list[AssetResult]:
        """Evaluate all assets concurrently with independent error handling."""

    def persist_states(self) -> None:
        """Persist state for each asset independently."""
```

### TopDetectorNotifier

```python
class TopDetectorNotifier:
    """Per-asset Telegram notification with deduplication.

    Sends alert on threshold crossing, resets when score drops below exit.
    Message format: asset symbol, score (3dp), signal names+strengths, "POTENTIAL TOP".
    """

    async def handle_result(
        self, symbol: str, result: ConfluenceResult, is_alert_active: bool,
        session: aiohttp.ClientSession,
    ) -> bool:
        ...
```

## Data Models

### TopDetectorState (Persisted per-asset)

```python
@dataclass
class TopDetectorState:
    """Persisted state of the top detector for a single asset."""
    version: int = 1
    last_eval_timestamp: int | None = None
    confluence_score: float = 0.0
    signal_active: dict[str, bool] = field(default_factory=dict)
    is_alert_active: bool = False       # True while score > exit_threshold after crossing entry
    last_notification_ts: int | None = None  # For Telegram dedup
    updated_at: str = ""                # ISO 8601 string
```

**JSON schema (persisted to `logs/top_detector_state_{symbol_lower}.json`):**

```json
{
  "version": 1,
  "last_eval_timestamp": 1700000000,
  "confluence_score": 0.82,
  "signal_active": {
    "rsi_overbought": true,
    "ema_overextension": true,
    "funding_rate": true,
    "bearish_divergence": false,
    "bollinger_band": true
  },
  "is_alert_active": true,
  "last_notification_ts": 1700000000,
  "updated_at": "2024-01-15T08:00:00Z"
}
```

### TopScorerConfig

```python
@dataclass
class TopScorerConfig:
    """Weight configuration for the top detector confluence scorer."""
    weight_rsi_overbought: float = 0.25
    weight_ema_overextension: float = 0.25
    weight_funding_rate: float = 0.20
    weight_bearish_divergence: float = 0.15
    weight_bollinger_band: float = 0.15
```

### TopDetectorSettings (Configuration)

```python
class TopDetectorSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TOP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── Thresholds ────────────────────────────────────────────────────
    confluence_threshold: float = Field(default=0.65, ge=0.1, le=0.95)
    exit_threshold: float = Field(default=0.30, ge=0.05, le=0.9)

    # ── Signal weights ────────────────────────────────────────────────
    weight_rsi_overbought: float = Field(default=0.25, ge=0.0, le=1.0)
    weight_ema_overextension: float = Field(default=0.25, ge=0.0, le=1.0)
    weight_funding_rate: float = Field(default=0.20, ge=0.0, le=1.0)
    weight_bearish_divergence: float = Field(default=0.15, ge=0.0, le=1.0)
    weight_bollinger_band: float = Field(default=0.15, ge=0.0, le=1.0)

    # ── RSI overbought params ─────────────────────────────────────────
    rsi_threshold_4h: float = Field(default=70.0, ge=50.0, le=100.0)
    rsi_threshold_daily: float = Field(default=75.0, ge=50.0, le=100.0)
    rsi_threshold_weekly: float = Field(default=80.0, ge=50.0, le=100.0)

    # ── EMA overextension params ──────────────────────────────────────
    ema_min_threshold_pct: float = Field(default=8.0, ge=1.0, le=50.0)
    ema_max_threshold_pct: float = Field(default=20.0, ge=2.0, le=100.0)

    # ── Funding rate params ───────────────────────────────────────────
    fund_threshold: float = Field(default=0.0001)
    fund_extreme_rate: float = Field(default=0.001)
    fund_staleness_hours: float = Field(default=9.0, gt=0.0)

    # ── Bearish divergence params ─────────────────────────────────────
    divergence_pivot_lookback: int = Field(default=5, ge=2, le=20)
    divergence_window: int = Field(default=20, ge=5, le=100)
    divergence_max_rsi_decline: float = Field(default=15.0, ge=1.0, le=50.0)

    # ── Bollinger Band params ─────────────────────────────────────────
    bb_period: int = Field(default=20, ge=5, le=100)
    bb_std_multiplier: float = Field(default=2.0, ge=1.0, le=4.0)
    bb_breach_scale: float = Field(default=0.5, ge=0.1, le=2.0)

    # ── Asset list ────────────────────────────────────────────────────
    multi_assets: str = Field(default="")  # TOP_MULTI_ASSETS, comma-separated

    # ── Validators ────────────────────────────────────────────────────
    @model_validator(mode="after")
    def _validate_thresholds(self) -> "TopDetectorSettings":
        if self.exit_threshold >= self.confluence_threshold:
            raise ValueError(
                f"exit_threshold ({self.exit_threshold}) must be strictly less than "
                f"confluence_threshold ({self.confluence_threshold})"
            )
        return self

    @model_validator(mode="after")
    def _validate_weights(self) -> "TopDetectorSettings":
        weights = [
            self.weight_rsi_overbought,
            self.weight_ema_overextension,
            self.weight_funding_rate,
            self.weight_bearish_divergence,
            self.weight_bollinger_band,
        ]
        if any(w < 0 for w in weights):
            raise ValueError("All signal weights must be non-negative")
        if sum(weights) == 0:
            raise ValueError("At least one signal weight must be greater than zero")
        return self
```

### SignalResult (Reused from Bottom Detector)

The Top Detector reuses the existing `SignalResult` dataclass from `src/bottom_detector/models.py`:

```python
@dataclass
class SignalResult:
    signal_type: str    # "rsi_overbought", "ema_overextension", "funding_rate",
                        # "bearish_divergence", "bollinger_band"
    strength: float     # 0.0 to 1.0
    available: bool     # True if signal could be computed
    status: str         # "ok", "insufficient_data", "unavailable", "flat_market"
    timestamp: int      # Unix timestamp of evaluation
    metadata: dict[str, object] = field(default_factory=dict)
```

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: RSI Overbought Signal Strength Mapping

*For any* valid 4H candle array (50+ bars, positive prices, high >= low, non-negative volume) and valid RSI thresholds, the RSI_Overbought_Analyzer SHALL produce signal strength exactly matching the confirming timeframe count mapping: 0 timeframes = 0.0, 1 timeframe = 0.3, 2 timeframes = 0.6, 3 timeframes = 1.0. The output strength SHALL always be one of these four values.

**Validates: Requirements 2.1, 2.2, 2.3**

### Property 2: RSI Overbought Analyzer Determinism

*For any* valid 4H candle array, running the RSI_Overbought_Analyzer twice on the same input SHALL produce identical SignalResult values (same strength, same status, same metadata).

**Validates: Requirements 2.7**

### Property 3: 4H to Daily Resampling Invariants

*For any* valid 4H candle array, resampling to daily candles SHALL produce daily bars where: daily high = max of constituent 4H highs, daily low = min of constituent 4H lows, daily volume = sum of constituent 4H volumes, daily open = first 4H open of the day, daily close = last 4H close of the day.

**Validates: Requirements 2.6**

### Property 4: EMA Overextension Signal Strength Correctness

*For any* valid 4H candle array (60+ bars, positive prices) and valid configuration (min_threshold < max_threshold), the EMA_Overextension_Analyzer SHALL produce: strength = 0.0 when close <= EMA50 or overextension_pct < min_threshold, and strength = min(1.0, (overextension_pct - min_threshold) / (max_threshold - min_threshold)) otherwise. The output strength SHALL always be in [0.0, 1.0].

**Validates: Requirements 3.1, 3.2, 3.3, 3.6**

### Property 5: Funding Rate Positive Signal Strength Correctness

*For any* non-empty list of funding rate entries where the most recent entry is within the staleness window, the Funding_Rate_Analyzer SHALL produce: strength = 0.0 when rate <= threshold, and strength = min(1.0, (rate - threshold) / (extreme_rate - threshold)) when rate > threshold. The output strength SHALL always be in [0.0, 1.0].

**Validates: Requirements 4.1, 4.2, 4.3**

### Property 6: Funding Rate Consecutive Positive Multiplier

*For any* funding rate sequence where the most recent entry exceeds the threshold AND 3+ consecutive entries are positive (each spaced within the max gap), the signal strength SHALL be multiplied by 1.5 (capped at 1.0). The resulting strength SHALL never exceed 1.0.

**Validates: Requirements 4.4**

### Property 7: Bearish Divergence Signal Strength Correctness

*For any* valid 4H candle array (50+ bars) where a bearish divergence is detected (price higher high + RSI lower high within the lookback window), the signal strength SHALL equal min(1.0, rsi_decline / max_rsi_decline). When no divergence is detected, strength SHALL be 0.0.

**Validates: Requirements 5.1, 5.3, 5.6**

### Property 8: Bearish Divergence Volume Multiplier

*For any* valid candle array where bearish divergence is detected AND the newer price high has lower volume than the older price high, the signal strength SHALL be multiplied by 1.3 (capped at 1.0). The resulting strength SHALL never exceed 1.0.

**Validates: Requirements 5.4**

### Property 9: Bollinger Band Signal Strength Correctness

*For any* valid 4H candle array (30+ bars, non-zero standard deviation) and valid configuration, the Bollinger_Band_Analyzer SHALL produce: strength = 0.0 when close <= upper_band, and strength = min(1.0, (close - upper_band) / (band_width * breach_scale)) when close > upper_band. The output strength SHALL always be in [0.0, 1.0].

**Validates: Requirements 6.1, 6.2, 6.3**

### Property 10: Confluence Score Output Range

*For any* valid inputs where each signal strength is in [0.0, 1.0] and all weights are non-negative with at least one weight > 0, the Confluence_Scorer SHALL produce a score in the range [0.0, 1.0] inclusive.

**Validates: Requirements 7.1, 7.5**

### Property 11: Confluence Score Bounded by Input Range

*For any* valid inputs where all signals are available and at least one weight > 0, the Confluence_Scorer SHALL produce a score satisfying: min(signal_strengths) <= score <= max(signal_strengths).

**Validates: Requirements 7.6**

### Property 12: Confluence Score Excludes Unavailable Signals

*For any* set of signal inputs where some signals are marked unavailable, the Confluence_Scorer SHALL compute the score using only available signals' strengths and weights, producing the same result as if the unavailable signals were never provided.

**Validates: Requirements 7.3**

### Property 13: Confluence Score Determinism

*For any* valid inputs, invoking the Confluence_Scorer twice with the same inputs SHALL produce bit-identical results.

**Validates: Requirements 7.7**

### Property 14: Notification Hysteresis State Machine

*For any* sequence of Confluence_Scores, the alert-active state SHALL transition to True only when score crosses above the alert threshold, and SHALL transition to False only when score drops below the exit threshold. While score is between exit_threshold and confluence_threshold, the alert-active state SHALL remain unchanged from its previous value. Only one notification SHALL be sent per threshold crossing event.

**Validates: Requirements 8.2, 8.3**

### Property 15: State Persistence Round-Trip

*For any* valid TopDetectorState object (score in [0.0, 1.0], valid signal_active dict, valid timestamps), saving to JSON and loading back SHALL produce an equivalent state object with all fields preserved.

**Validates: Requirements 10.6**

### Property 16: Configuration Validation Rejects Invalid Configs

*For any* configuration where exit_threshold >= confluence_threshold, OR any signal weight is negative, OR all signal weights are zero, the TopDetectorSettings constructor SHALL raise a ValueError.

**Validates: Requirements 11.3, 11.4, 11.5**

### Property 17: Asset List Parsing Correctness

*For any* comma-separated string of valid alphanumeric symbols, parsing SHALL produce a list of uppercase trimmed symbols. *For any* string containing non-alphanumeric characters in a symbol position, parsing SHALL reject with a non-zero exit.

**Validates: Requirements 1.5, 1.6**

### Property 18: 4H Boundary Calculation

*For any* Unix timestamp, the next 4H UTC boundary SHALL be one of {00:00, 04:00, 08:00, 12:00, 16:00, 20:00} UTC, and SHALL be strictly greater than the input timestamp, and SHALL be at most 4 hours after the input timestamp.

**Validates: Requirements 9.1**

## Error Handling

### Analyzer Errors

| Condition | Behavior |
|-----------|----------|
| Insufficient candle data (< required bars) | Return SignalResult with strength=0.0, status="insufficient_data" |
| Invalid candle data (non-positive prices, negative volume) | Return SignalResult with strength=0.0, status="invalid_data" |
| Flat market (zero standard deviation for Bollinger) | Return SignalResult with strength=0.0, status="flat_market" |
| Close below EMA50 (EMA analyzer) | Return SignalResult with strength=0.0, status="below_ema" |
| No divergence detected (Bearish Divergence) | Return SignalResult with strength=0.0, status="no_divergence" |

### Fetcher Errors

| Condition | Behavior |
|-----------|----------|
| Binance API timeout (> 15s) | Log warning, mark asset as failed for this cycle |
| Invalid response (malformed JSON) | Log warning, skip asset for this cycle |
| Funding rate data stale (> staleness window) | Mark funding signal as unavailable, proceed with other signals |
| HTTP 4xx/5xx from Binance | Log warning, skip asset for this cycle |

### State Persistence Errors

| Condition | Behavior |
|-----------|----------|
| State file missing | Start with fresh state, log informational message |
| State file contains invalid JSON | Start with fresh state, log informational message |
| Filesystem write error (disk full, permissions) | Log error, retain state in memory, retry next cycle |
| Atomic write interrupted | Temp file left behind; next write creates new temp file |

### Configuration Errors

| Condition | Behavior |
|-----------|----------|
| exit_threshold >= confluence_threshold | Exit with non-zero code, error message identifying the issue |
| Any signal weight negative | Exit with non-zero code, error message identifying the weight |
| All signal weights zero | Exit with non-zero code, error message |
| Invalid symbol in TOP_MULTI_ASSETS | Exit with non-zero code, error message identifying the symbol |
| Unparseable environment variable value | Exit with non-zero code, pydantic validation error |

### Notification Errors

| Condition | Behavior |
|-----------|----------|
| Telegram credentials missing | Log warning at startup, operate without notifications |
| Telegram send fails (network/HTTP error) | Log warning, continue normal operation, no retry |

## Testing Strategy

### Property-Based Tests (Hypothesis)

The project already uses Hypothesis for property-based testing. The Top Detector will follow the same patterns.

**Library:** `hypothesis` (already in project dependencies)
**Minimum iterations:** 100 per property (configured via `@settings(max_examples=100)`)
**Tag format:** Comment referencing design property, e.g., `# Feature: altcoin-top-detector, Property 1: RSI Overbought Signal Strength Mapping`

**Test file structure:**
```
tests/
├── test_top_detector_properties.py       # Properties 1-18 (pure function tests)
├── test_top_detector_unit.py             # Example-based unit tests
└── test_top_detector_integration.py      # Integration tests (mocked I/O)
```

**Property tests cover:**
- All 18 correctness properties defined above
- Each property implemented as a single Hypothesis test with `@given` decorator
- Custom strategies for generating:
  - Valid candle arrays (configurable length, positive prices, high >= low, non-negative volume)
  - Funding rate entry lists (varying timestamps and rates)
  - TopDetectorState objects (valid field ranges)
  - Weight configurations (non-negative, at least one > 0)
  - Score sequences for hysteresis testing

**Property test configuration:**
- Each test runs minimum 100 iterations
- Each test references its design document property via comment tag
- Single property-based test per correctness property

### Unit Tests (Example-Based)

Unit tests cover specific examples, edge cases, and error conditions:

- **Edge cases:** Insufficient data (< min bars), flat market, stale funding data, empty inputs
- **Configuration validation:** Invalid thresholds, negative weights, all-zero weights, invalid symbols
- **Signal strength boundaries:** Exact 0.0 and 1.0 outputs at boundary conditions
- **Notification formatting:** Verify message contains asset symbol, score (3dp), signal names, "POTENTIAL TOP"
- **CLI subcommands:** tick (single eval + exit), run (loop structure), status (print state)

### Integration Tests (Mocked I/O)

Integration tests verify the full pipeline with mocked external dependencies:

- **Data fetching:** Mocked HTTP responses for Binance spot and futures APIs
- **Multi-asset evaluation:** Verify concurrent evaluation with one asset failing
- **Telegram notifications:** Verify deduplication (only notify on threshold crossing, reset on exit)
- **State persistence:** Verify atomic write, load-after-restart, fresh-start on corruption
- **Scheduling:** Verify 4H boundary calculation and wait logic
- **End-to-end tick:** Full evaluation cycle with mocked fetchers, verify state update and notification

