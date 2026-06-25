# Technical Design: Macro Bottom Detector

## Overview

The Macro Bottom Detector is a standalone module (`src/macro_bottom_detector/`) that identifies macro-scale market bottoms across 11 cryptocurrency assets using daily and weekly timeframe signals. It evaluates five orthogonal macro indicators — MA200 distance, weekly RSI extremes, volatility compression, long-term funding rate trends, and ATH drawdown — once per day at 00:00 UTC. A weighted confluence score determines whether a macro bottom alert is warranted, with a 30-day cooldown per asset to prevent alert fatigue.

### Design Principles

1. **Pure-function analyzers**: Each signal analyzer is a stateless pure function that accepts data and returns a signal strength. No I/O inside analyzers.
2. **Reuse over duplication**: Extends existing `BinanceCandleFetcher` (new interval parameter) and `FundingRateFetcher` (longer limit) rather than creating new fetcher classes.
3. **Module isolation**: Lives entirely in `src/macro_bottom_detector/` — does not modify any `src/bottom_detector/` files.
4. **Parallel evaluation**: Uses `asyncio.gather` to evaluate all assets concurrently.
5. **Atomic persistence**: Per-asset state written via temp-file-then-replace pattern (same as existing `state_store.py`).
6. **Testability**: All scoring and analysis logic is property-testable with Hypothesis.

### Key Design Decisions

| Decision | Rationale |
|----------|-----------|
| Separate module (`src/macro_bottom_detector/`) | Avoids coupling with 4H detector; different cadence, different signals, different state |
| Extend BinanceCandleFetcher with `interval` param | Reuses proven parsing logic; only the URL query param changes |
| Extend FundingRateFetcher with higher `limit` | Same API, same parsing; just request more history |
| Weighted average (not voting) | Continuous signal strength; bounded output; tunable per-signal importance |
| 30-day cooldown (not hysteresis) | Macro bottoms are rare events; cooldown prevents alert fatigue during prolonged bottom conditions |
| Daily evaluation at 00:00 UTC | Matches daily candle close; avoids excessive API calls for macro-timeframe signals |
| Per-asset independent state | One asset's failure doesn't affect others; restart-safe |
| `MACRO_` env prefix | Avoids collision with existing `BOTTOM_` prefix settings |

## Architecture

```mermaid
graph TD
    subgraph "Data Layer (I/O)"
        F1[BinanceCandleFetcher - daily]
        F2[BinanceCandleFetcher - weekly]
        F3[FundingRateFetcher - 90+ entries]
    end

    subgraph "Analysis Layer (Pure Functions)"
        A1[MA200DistanceAnalyzer]
        A2[WeeklyRSIAnalyzer]
        A3[VolatilityCompressionAnalyzer]
        A4[FundingTrendAnalyzer]
        A5[ATHDrawdownAnalyzer]
    end

    subgraph "Scoring Layer (Pure Function)"
        CS[MacroConfluenceScorer]
    end

    subgraph "Orchestration Layer"
        MD[MacroDetector]
        SS[MacroStateStore]
        NT[MacroNotifier]
        CD[CooldownManager]
    end

    subgraph "CLI Layer"
        CLI[bottom_detector_cli.py --macro]
    end

    F1 --> A1
    F1 --> A3
    F1 --> A5
    F2 --> A2
    F3 --> A4

    A1 --> CS
    A2 --> CS
    A3 --> CS
    A4 --> CS
    A5 --> CS

    CS --> MD
    MD --> SS
    MD --> NT
    MD --> CD
    CLI --> MD
```


### Module Layout

```
src/
├── macro_bottom_detector/
│   ├── __init__.py
│   ├── config.py              # MacroConfig (pydantic-settings, MACRO_ prefix)
│   ├── models.py              # MacroState, MacroSignalResult, MacroConfluenceResult
│   ├── analyzers/
│   │   ├── __init__.py
│   │   ├── ma200_distance.py  # MA200 distance signal (pure)
│   │   ├── weekly_rsi.py      # Weekly RSI extreme signal (pure)
│   │   ├── volatility_compression.py  # Volatility compression signal (pure)
│   │   ├── funding_trend.py   # Long-term funding trend signal (pure)
│   │   └── ath_drawdown.py    # ATH drawdown signal (pure)
│   ├── scorer.py              # MacroConfluenceScorer (pure)
│   ├── detector.py            # MacroDetector orchestrator
│   ├── state_store.py         # Per-asset atomic JSON state persistence
│   └── notifier.py            # Telegram macro alert notifications
├── bottom_detector/           # (unchanged — not modified)
│   └── ...
├── bottom_detector_cli.py     # Extended with --macro flag
```

## Components and Interfaces

### MacroConfig (Configuration)

```python
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class MacroConfig(BaseSettings):
    """Configuration for the Macro Bottom Detector.

    All fields read from environment variables with MACRO_ prefix.
    Falls back to .env file values.
    """

    model_config = SettingsConfigDict(
        env_prefix="MACRO_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── Asset list ────────────────────────────────────────────────────
    assets: str = Field(
        default="ETH,BTC,SOL,XRP,DOGE,XLM,AVAX,NEAR,SUI,LTC,TRX"
    )

    # ── Confluence threshold ──────────────────────────────────────────
    confluence_threshold: float = Field(default=0.60, ge=0.1, le=0.95)

    # ── Signal weights ────────────────────────────────────────────────
    weight_ma200: float = Field(default=0.25, ge=0.0)
    weight_weekly_rsi: float = Field(default=0.25, ge=0.0)
    weight_volatility: float = Field(default=0.15, ge=0.0)
    weight_funding: float = Field(default=0.15, ge=0.0)
    weight_ath_drawdown: float = Field(default=0.20, ge=0.0)

    # ── MA200 analyzer params ─────────────────────────────────────────
    ma200_max_distance: float = Field(default=0.40, gt=0.0)

    # ── Weekly RSI analyzer params ────────────────────────────────────
    weekly_rsi_threshold: float = Field(default=30.0, gt=0.0, lt=100.0)
    weekly_rsi_extreme: float = Field(default=15.0, gt=0.0, lt=100.0)

    # ── Volatility compression params ─────────────────────────────────
    vol_percentile_threshold: float = Field(default=0.20, gt=0.0, le=1.0)

    # ── Funding trend params ──────────────────────────────────────────
    funding_threshold: float = Field(default=-0.0001)
    funding_extreme: float = Field(default=-0.001)

    # ── ATH drawdown params ───────────────────────────────────────────
    ath_drawdown_min: float = Field(default=0.50, ge=0.0, le=1.0)
    ath_drawdown_max: float = Field(default=0.85, ge=0.0, le=1.0)

    # ── Alert cooldown ────────────────────────────────────────────────
    alert_cooldown_days: int = Field(default=30, ge=1)

    # ── Validators ────────────────────────────────────────────────────

    @model_validator(mode="after")
    def _validate_weights(self) -> "MacroConfig":
        """All weights must be non-negative and at least one > 0."""
        weights = [
            self.weight_ma200,
            self.weight_weekly_rsi,
            self.weight_volatility,
            self.weight_funding,
            self.weight_ath_drawdown,
        ]
        if any(w < 0 for w in weights):
            raise ValueError("All signal weights must be non-negative")
        if sum(weights) == 0:
            raise ValueError(
                "At least one signal weight must be greater than zero"
            )
        return self

    @model_validator(mode="after")
    def _validate_ath_drawdown_range(self) -> "MacroConfig":
        """ath_drawdown_max must be > ath_drawdown_min."""
        if self.ath_drawdown_max <= self.ath_drawdown_min:
            raise ValueError(
                f"ath_drawdown_max ({self.ath_drawdown_max}) must be greater than "
                f"ath_drawdown_min ({self.ath_drawdown_min})"
            )
        return self

    @model_validator(mode="after")
    def _validate_weekly_rsi_range(self) -> "MacroConfig":
        """weekly_rsi_extreme must be < weekly_rsi_threshold."""
        if self.weekly_rsi_extreme >= self.weekly_rsi_threshold:
            raise ValueError(
                f"weekly_rsi_extreme ({self.weekly_rsi_extreme}) must be less than "
                f"weekly_rsi_threshold ({self.weekly_rsi_threshold})"
            )
        return self

    @model_validator(mode="after")
    def _validate_funding_range(self) -> "MacroConfig":
        """funding_extreme must be < funding_threshold."""
        if self.funding_extreme >= self.funding_threshold:
            raise ValueError(
                f"funding_extreme ({self.funding_extreme}) must be less than "
                f"funding_threshold ({self.funding_threshold})"
            )
        return self

    def parse_assets(self) -> list[str]:
        """Parse the assets string into a validated list of uppercase symbols."""
        tokens = self.assets.split(",")
        symbols = [t.strip().upper() for t in tokens if t.strip()]
        for symbol in symbols:
            if not symbol.isalnum():
                raise ValueError(
                    f"Invalid symbol '{symbol}' — must contain only alphanumeric characters"
                )
        return symbols
```


### MacroState (Data Model)

```python
from dataclasses import dataclass, field


@dataclass
class MacroState:
    """Per-asset macro detector state, persisted to JSON."""

    last_eval_ts: int | None = None
    score: float = 0.0
    signal_available: dict[str, bool] = field(default_factory=dict)
    signal_strengths: dict[str, float] = field(default_factory=dict)
    last_alert_ts: int | None = None
    is_macro_bottom: bool = False
```

**JSON schema (persisted to `logs/macro_bottom_state_{symbol_lower}.json`):**

```json
{
    "version": 1,
    "last_eval_ts": 1700000000,
    "score": 0.72,
    "signal_available": {
        "ma200_distance": true,
        "weekly_rsi": true,
        "volatility_compression": true,
        "funding_trend": false,
        "ath_drawdown": true
    },
    "signal_strengths": {
        "ma200_distance": 0.65,
        "weekly_rsi": 0.80,
        "volatility_compression": 0.40,
        "funding_trend": 0.0,
        "ath_drawdown": 0.55
    },
    "last_alert_ts": 1699000000,
    "is_macro_bottom": true,
    "updated_at": "2024-01-15T00:00:00Z"
}
```

### MacroSignalResult (Data Model)

```python
@dataclass
class MacroSignalResult:
    """Result from a single macro signal analyzer."""

    signal_type: str       # "ma200_distance", "weekly_rsi", etc.
    strength: float        # 0.0 to 1.0
    available: bool        # True if signal could be computed
    metadata: dict = field(default_factory=dict)  # Signal-specific details
```

### BinanceCandleFetcher Extension

The existing `BinanceCandleFetcher` is extended with an `interval` parameter:

```python
class BinanceCandleFetcher:
    """Fetches OHLCV klines from Binance public API for any {SYMBOL}USDT pair.

    Parameters
    ----------
    symbol : str
        Base asset ticker (e.g., "ETH", "BTC"). Appends "USDT" automatically.
    limit : int
        Number of candles to request (default 200).
    interval : str
        Candle interval (default "4h"). Supports: "1d", "1w", "4h", etc.
    """

    def __init__(
        self, symbol: str, limit: int = 200, interval: str = "4h"
    ) -> None:
        self._pair = f"{symbol.upper()}USDT"
        self._limit = limit
        self._interval = interval

    async def fetch(self, session: aiohttp.ClientSession) -> list[dict] | None:
        """Fetch candles from Binance. URL uses self._interval."""
        url = (
            f"{BINANCE_SPOT_BASE}{KLINES_ENDPOINT}"
            f"?symbol={self._pair}&interval={self._interval}&limit={self._limit}"
        )
        # ... same timeout/parse logic as existing implementation
```

The macro detector instantiates two fetchers per asset:
- `BinanceCandleFetcher(symbol, limit=200, interval="1d")` for daily candles
- `BinanceCandleFetcher(symbol, limit=52, interval="1w")` for weekly candles

### FundingRateFetcher Extension

The existing `FundingRateFetcher` already accepts a `symbol` parameter. For macro use, it is instantiated with a higher limit:

```python
# In the macro detector, override the module-level FUNDING_RATE_LIMIT
# by passing limit to the constructor or using a subclass.
# Simplest approach: add an optional `limit` parameter to __init__:

class FundingRateFetcher:
    def __init__(
        self,
        symbol: str = "ETHUSDT",
        cache_ttl_seconds: float = CACHE_TTL_SECONDS,
        limit: int = FUNDING_RATE_LIMIT,  # NEW: default 20, macro uses 100
    ) -> None:
        self._symbol = symbol.upper()
        self._limit = limit
        # ... rest unchanged
```

The macro detector instantiates: `FundingRateFetcher(symbol=f"{symbol}USDT", limit=100)`

### MA200 Distance Analyzer

```python
def analyze_ma200_distance(
    daily_candles: list[dict],
    *,
    max_distance: float = 0.40,
) -> MacroSignalResult:
    """Pure function. Computes MA200 distance signal.

    Parameters
    ----------
    daily_candles : list[dict]
        200 daily candles with 'close' field.
    max_distance : float
        Maximum distance for full signal strength (default 0.40 = 40%).

    Returns
    -------
    MacroSignalResult
        strength=0.0 if close >= MA200, else min(1.0, abs(distance)/max_distance).
        available=False if fewer than 200 candles.
    """
```

**Logic:**
1. If `len(daily_candles) < 200`: return unavailable
2. Compute MA200 = mean of all 200 close prices
3. Compute distance = `(close - MA200) / MA200`
4. If distance >= 0: strength = 0.0
5. Else: strength = `min(1.0, abs(distance) / max_distance)`

### Weekly RSI Analyzer

```python
def analyze_weekly_rsi(
    weekly_candles: list[dict],
    *,
    rsi_period: int = 14,
    threshold: float = 30.0,
    extreme: float = 15.0,
) -> MacroSignalResult:
    """Pure function. Computes weekly RSI extreme signal.

    Parameters
    ----------
    weekly_candles : list[dict]
        52 weekly candles with 'close' field.
    rsi_period : int
        RSI lookback period (default 14).
    threshold : float
        RSI level below which signal activates (default 30).
    extreme : float
        RSI level at which signal reaches full strength (default 15).

    Returns
    -------
    MacroSignalResult
        strength=0.0 if RSI >= threshold, else min(1.0, (threshold-rsi)/(threshold-extreme)).
        available=False if fewer than rsi_period+2 weekly candles.
    """
```

**Logic:**
1. If `len(weekly_candles) < rsi_period + 2`: return unavailable
2. Compute 14-period RSI from weekly closes using standard Wilder smoothing
3. If RSI >= threshold: strength = 0.0
4. Else: strength = `min(1.0, (threshold - rsi) / (threshold - extreme))`

### Volatility Compression Analyzer

```python
def analyze_volatility_compression(
    daily_candles: list[dict],
    *,
    rolling_window: int = 30,
    percentile_threshold: float = 0.20,
) -> MacroSignalResult:
    """Pure function. Computes volatility compression signal.

    Parameters
    ----------
    daily_candles : list[dict]
        200 daily candles with 'close' field.
    rolling_window : int
        Window for rolling std dev of log returns (default 30).
    percentile_threshold : float
        Percentile below which signal activates (default 0.20 = 20th percentile).

    Returns
    -------
    MacroSignalResult
        strength=0.0 if percentile >= threshold,
        else min(1.0, (threshold - percentile) / threshold).
        available=False if fewer than 60 candles.
    """
```

**Logic:**
1. If `len(daily_candles) < 2 * rolling_window`: return unavailable (need 60 candles minimum)
2. Compute daily log returns: `ln(close[i] / close[i-1])`
3. Compute rolling 30-day std dev of log returns for each position
4. Compute percentile rank of current (last) rolling volatility within the full series
5. If percentile >= threshold: strength = 0.0
6. Else: strength = `min(1.0, (threshold - percentile) / threshold)`

### Funding Trend Analyzer

```python
def analyze_funding_trend(
    funding_rates: list[dict],
    *,
    threshold: float = -0.0001,
    extreme: float = -0.001,
    min_days: int = 30,
) -> MacroSignalResult:
    """Pure function. Computes long-term funding trend signal.

    Parameters
    ----------
    funding_rates : list[dict]
        Funding rate entries with 'timestamp' and 'rate' fields.
        Expected: 90+ entries covering 30 days of 8-hourly data.
    threshold : float
        Average rate below which signal activates (default -0.0001).
    extreme : float
        Average rate at which signal reaches full strength (default -0.001).
    min_days : int
        Minimum days of data required (default 30).

    Returns
    -------
    MacroSignalResult
        strength=0.0 if avg_rate >= threshold,
        else min(1.0, (threshold - avg_rate) / (threshold - extreme)).
        available=False if insufficient data.
    """
```

**Logic:**
1. If data spans fewer than `min_days` days: return unavailable
2. Compute average funding rate over the most recent 30 days of entries
3. If avg_rate >= threshold: strength = 0.0
4. Else: strength = `min(1.0, (threshold - avg_rate) / (threshold - extreme))`

### ATH Drawdown Analyzer

```python
def analyze_ath_drawdown(
    daily_candles: list[dict],
    *,
    drawdown_min: float = 0.50,
    drawdown_max: float = 0.85,
) -> MacroSignalResult:
    """Pure function. Computes ATH drawdown signal.

    Parameters
    ----------
    daily_candles : list[dict]
        Daily candles with 'high' and 'close' fields.
    drawdown_min : float
        Minimum drawdown to activate signal (default 0.50 = 50%).
    drawdown_max : float
        Drawdown at which signal reaches full strength (default 0.85 = 85%).

    Returns
    -------
    MacroSignalResult
        strength=0.0 if drawdown <= drawdown_min,
        else min(1.0, (drawdown - drawdown_min) / (drawdown_max - drawdown_min)).
        Uses max(highs) from available candles as ATH proxy.
    """
```

**Logic:**
1. Compute ATH = max of all high prices across available candles
2. Compute drawdown = `(ATH - close) / ATH`
3. If drawdown <= drawdown_min: strength = 0.0
4. Else: strength = `min(1.0, (drawdown - drawdown_min) / (drawdown_max - drawdown_min))`
5. Note: No minimum candle requirement — uses whatever is available (per Req 9.5)

### MacroConfluenceScorer

```python
@dataclass
class MacroConfluenceResult:
    score: float                        # 0.0 to 1.0
    status: str                         # "ok", "no_data"
    signal_strengths: dict[str, float]
    signal_available: dict[str, bool]
    effective_weights: dict[str, float]


def compute_macro_confluence(
    signals: dict[str, MacroSignalResult],
    weights: dict[str, float],
) -> MacroConfluenceResult:
    """Pure function. Computes weighted average of available macro signals.

    Parameters
    ----------
    signals : dict[str, MacroSignalResult]
        Signal results keyed by signal type name.
    weights : dict[str, float]
        Weights keyed by signal type name (must be non-negative).

    Returns
    -------
    MacroConfluenceResult
        Weighted average score normalized across available signals only.
        Returns score=0.0 with status="no_data" if no signals are available.
    """
```

**Logic:**
1. Filter to available signals only
2. If no available signals: return score=0.0, status="no_data"
3. Compute sum of weights for available signals
4. If sum = 0: return score=0.0, status="no_data"
5. Compute weighted average: `sum(strength_i * weight_i) / sum(weight_i)` for available signals
6. Return score clamped to [0.0, 1.0]


### MacroDetector (Orchestrator)

```python
class MacroDetector:
    """Orchestrates parallel macro bottom evaluation for all configured assets.

    Parameters
    ----------
    config : MacroConfig
        Macro detector configuration.
    """

    def __init__(self, config: MacroConfig) -> None:
        self._config = config
        self._assets = config.parse_assets()
        self._states: dict[str, MacroState] = {}
        self._load_states()

    async def evaluate_all(
        self, session: aiohttp.ClientSession
    ) -> list[AssetMacroResult]:
        """Evaluate all assets concurrently using asyncio.gather.

        For each asset:
        1. Fetch daily candles (200, interval=1d)
        2. Fetch weekly candles (52, interval=1w)
        3. Fetch funding rates (limit=100)
        4. Run all 5 analyzers
        5. Compute confluence score
        6. Check threshold + cooldown → decide alert

        Returns list of per-asset results.
        """
        eval_timestamp = int(time.time())
        coros = [
            self._evaluate_single(symbol, session, eval_timestamp)
            for symbol in self._assets
        ]
        raw_results = await asyncio.gather(*coros, return_exceptions=True)

        results: list[AssetMacroResult] = []
        for i, raw in enumerate(raw_results):
            if isinstance(raw, BaseException):
                symbol = self._assets[i]
                logger.error("Macro eval for %s raised: %s", symbol, raw)
                results.append(AssetMacroResult(
                    symbol=symbol, result=None, error=str(raw)
                ))
            else:
                results.append(raw)

        # Log summary
        success = sum(1 for r in results if r.success)
        failed = len(results) - success
        logger.info(
            "Macro evaluation: %d/%d succeeded, %d failed",
            success, len(results), failed,
        )

        return results

    async def _evaluate_single(
        self,
        symbol: str,
        session: aiohttp.ClientSession,
        eval_timestamp: int,
    ) -> AssetMacroResult:
        """Evaluate a single asset. Fetches data, runs analyzers, scores."""
        # Fetch data (failures return None, don't crash)
        daily_fetcher = BinanceCandleFetcher(symbol, limit=200, interval="1d")
        weekly_fetcher = BinanceCandleFetcher(symbol, limit=52, interval="1w")
        funding_fetcher = FundingRateFetcher(
            symbol=f"{symbol}USDT", limit=100
        )

        daily_candles, weekly_candles, funding_rates = await asyncio.gather(
            daily_fetcher.fetch(session),
            weekly_fetcher.fetch(session),
            funding_fetcher.fetch(session),
            return_exceptions=True,
        )

        # Handle exceptions from gather
        if isinstance(daily_candles, BaseException):
            daily_candles = None
        if isinstance(weekly_candles, BaseException):
            weekly_candles = None
        if isinstance(funding_rates, BaseException):
            funding_rates = None

        # Run analyzers (each handles None/insufficient data gracefully)
        signals: dict[str, MacroSignalResult] = {}

        signals["ma200_distance"] = analyze_ma200_distance(
            daily_candles or [],
            max_distance=self._config.ma200_max_distance,
        )
        signals["weekly_rsi"] = analyze_weekly_rsi(
            weekly_candles or [],
            threshold=self._config.weekly_rsi_threshold,
            extreme=self._config.weekly_rsi_extreme,
        )
        signals["volatility_compression"] = analyze_volatility_compression(
            daily_candles or [],
            percentile_threshold=self._config.vol_percentile_threshold,
        )
        signals["funding_trend"] = analyze_funding_trend(
            funding_rates or [],
            threshold=self._config.funding_threshold,
            extreme=self._config.funding_extreme,
        )
        signals["ath_drawdown"] = analyze_ath_drawdown(
            daily_candles or [],
            drawdown_min=self._config.ath_drawdown_min,
            drawdown_max=self._config.ath_drawdown_max,
        )

        # Compute confluence
        weights = {
            "ma200_distance": self._config.weight_ma200,
            "weekly_rsi": self._config.weight_weekly_rsi,
            "volatility_compression": self._config.weight_volatility,
            "funding_trend": self._config.weight_funding,
            "ath_drawdown": self._config.weight_ath_drawdown,
        }
        confluence = compute_macro_confluence(signals, weights)

        # Update state
        state = self._states[symbol]
        state.last_eval_ts = eval_timestamp
        state.score = confluence.score
        state.signal_available = confluence.signal_available
        state.signal_strengths = confluence.signal_strengths
        state.is_macro_bottom = confluence.score >= self._config.confluence_threshold

        return AssetMacroResult(symbol=symbol, result=confluence, error=None)

    def should_alert(self, symbol: str, eval_timestamp: int) -> bool:
        """Check if an alert should fire for this asset.

        Returns True if:
        1. Score >= confluence_threshold (is_macro_bottom)
        2. Cooldown has elapsed (>= 30 days since last_alert_ts, or no prior alert)
        """
        state = self._states[symbol]
        if not state.is_macro_bottom:
            return False
        if state.last_alert_ts is None:
            return True
        elapsed_days = (eval_timestamp - state.last_alert_ts) / 86400
        return elapsed_days >= self._config.alert_cooldown_days

    def record_alert(self, symbol: str, eval_timestamp: int) -> None:
        """Record that an alert was sent for this asset."""
        self._states[symbol].last_alert_ts = eval_timestamp

    def persist_states(self) -> None:
        """Persist all asset states independently."""
        for symbol in self._assets:
            try:
                save_macro_state(self._states[symbol], symbol)
            except Exception as e:
                logger.warning("Failed to persist macro state for %s: %s", symbol, e)

    def _load_states(self) -> None:
        """Load persisted state for each asset."""
        for symbol in self._assets:
            self._states[symbol] = load_macro_state(symbol) or MacroState()
```

### MacroStateStore

```python
STATE_VERSION = 1


def state_path_for_symbol(symbol: str) -> Path:
    """Compute state file path: logs/macro_bottom_state_{symbol_lower}.json"""
    return Path(f"logs/macro_bottom_state_{symbol.lower()}.json")


def save_macro_state(state: MacroState, symbol: str) -> None:
    """Persist macro state atomically using temp-file-then-replace."""
    path = state_path_for_symbol(symbol)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(_state_to_dict(state), f, indent=2)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def load_macro_state(symbol: str) -> MacroState | None:
    """Load macro state from JSON. Returns None if missing/invalid."""
    path = state_path_for_symbol(symbol)
    if not path.exists():
        return None
    try:
        with path.open("r", encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict) or d.get("version") != STATE_VERSION:
            return None
        return _dict_to_state(d)
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return None
```

### MacroNotifier

```python
class MacroNotifier:
    """Sends Telegram alerts for macro bottom detections.

    Formats messages distinctly from 4H bottom detector alerts
    (uses 📊 MACRO BOTTOM prefix instead of 🟢 BOTTOM DETECTOR).
    """

    def __init__(self, bot_token: str | None, chat_id: str | None) -> None:
        self._token = (bot_token or "").strip()
        self._chat_id = (chat_id or "").strip()
        self._enabled = bool(self._token and self._chat_id)

    @classmethod
    def from_env(cls) -> "MacroNotifier":
        """Create from TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID env vars."""
        return cls(
            bot_token=os.environ.get("TELEGRAM_BOT_TOKEN", ""),
            chat_id=os.environ.get("TELEGRAM_CHAT_ID", ""),
        )

    @property
    def enabled(self) -> bool:
        return self._enabled

    async def send_macro_alert(
        self,
        symbol: str,
        confluence: MacroConfluenceResult,
        session: aiohttp.ClientSession,
    ) -> bool:
        """Send macro bottom alert. Returns True on success."""
        if not self._enabled:
            return False
        message = self._format_macro_alert(symbol, confluence)
        return await self._send(message, session)

    def _format_macro_alert(
        self, symbol: str, confluence: MacroConfluenceResult
    ) -> str:
        """Format macro alert distinctly from 4H alerts."""
        lines = [
            "📊 MACRO BOTTOM DETECTED",
            "",
            f"Asset: {symbol.upper()}",
            f"Macro Score: {confluence.score:.3f}",
            "",
            "Signal Strengths:",
        ]
        for name, strength in sorted(confluence.signal_strengths.items()):
            available = confluence.signal_available.get(name, False)
            status = f"{strength:.3f}" if available else "N/A"
            lines.append(f"  • {name}: {status}")
        lines.append("")
        lines.append("⏰ Timeframe: Daily/Weekly (Macro)")
        return "\n".join(lines)

    async def _send(self, text: str, session: aiohttp.ClientSession) -> bool:
        """Send via Telegram Bot API. No retry on failure."""
        url = f"https://api.telegram.org/bot{self._token}/sendMessage"
        try:
            async with session.post(
                url,
                json={"chat_id": self._chat_id, "text": text[:4000]},
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                if resp.status >= 400:
                    logger.warning("Macro Telegram alert failed: HTTP %s", resp.status)
                    return False
                return True
        except Exception as e:
            logger.warning("Macro Telegram alert send failed: %s", e)
            return False
```


### CLI Integration

The existing `bottom_detector_cli.py` is extended with a `--macro` flag on `tick`, `run`, and `status` subcommands:

```python
# In parse_args():
s_run.add_argument("--macro", action="store_true", help="Macro bottom detector mode")
s_tick.add_argument("--macro", action="store_true", help="Macro bottom detector mode")
s_status.add_argument("--macro", action="store_true", help="Show macro detector status")

# In main():
if args.cmd == "run" and getattr(args, "macro", False):
    exit_code = asyncio.run(_cmd_run_macro(args))
elif args.cmd == "tick" and getattr(args, "macro", False):
    exit_code = asyncio.run(_cmd_tick_macro(args))
elif args.cmd == "status" and getattr(args, "macro", False):
    exit_code = _cmd_status_macro(args)
```

**`_cmd_tick_macro`**: Single evaluation cycle for all assets, persist states, exit.

**`_cmd_run_macro`**: Continuous loop sleeping until next 00:00 UTC, then evaluating.

**`_cmd_status_macro`**: Table display showing each asset's symbol, macro score, last alert date, and cooldown status (days remaining or "ready").

### Daily Scheduler

```python
def seconds_until_next_midnight_utc(now_ts: int) -> float:
    """Compute seconds until next 00:00 UTC."""
    now_dt = datetime.fromtimestamp(now_ts, tz=timezone.utc)
    next_midnight = now_dt.replace(
        hour=0, minute=0, second=0, microsecond=0
    ) + timedelta(days=1)
    return (next_midnight - now_dt).total_seconds()
```

## Data Models

### AssetMacroResult

```python
@dataclass
class AssetMacroResult:
    """Result of evaluating a single asset for macro bottom."""

    symbol: str
    result: MacroConfluenceResult | None
    error: str | None = None

    @property
    def success(self) -> bool:
        return self.result is not None
```

## Error Handling

### Analyzer Errors

| Condition | Behavior |
|-----------|----------|
| Insufficient daily candles (< 200 for MA200) | Return MacroSignalResult with available=False |
| Insufficient weekly candles (< 16 for RSI) | Return MacroSignalResult with available=False |
| Insufficient daily candles (< 60 for volatility) | Return MacroSignalResult with available=False |
| Insufficient funding data (< 30 days) | Return MacroSignalResult with available=False |
| Zero price in candles (division by zero) | Return MacroSignalResult with available=False |

### Fetcher Errors

| Condition | Behavior |
|-----------|----------|
| Binance API non-200 | Log warning, return None for that asset's data |
| Binance API timeout (> 15s) | Log warning, return None |
| Funding rate API failure | Log warning, return None; signal marked unavailable |
| One asset fetch fails | Other assets continue evaluation unaffected |

### State Persistence Errors

| Condition | Behavior |
|-----------|----------|
| State file missing or invalid JSON | Start with fresh MacroState |
| Filesystem write error | Log warning, continue with other assets |
| Atomic write interrupted | Temp file left behind; next write creates new temp |

### Configuration Errors

| Condition | Behavior |
|-----------|----------|
| Invalid symbol (non-alphanumeric) | Exit with non-zero code, error message identifying symbol |
| MACRO_CONFLUENCE_THRESHOLD outside [0.1, 0.95] | Validation error at startup |
| All weights = 0 | Validation error at startup |
| Negative weight | Validation error at startup |
| ath_drawdown_max <= ath_drawdown_min | Validation error at startup |
| weekly_rsi_extreme >= weekly_rsi_threshold | Validation error at startup |
| funding_extreme >= funding_threshold | Validation error at startup |

### Notification Errors

| Condition | Behavior |
|-----------|----------|
| Telegram credentials missing | Log warning at startup, operate without notifications |
| Telegram send fails | Log warning, continue normal operation, no retry |

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: Asset List Parsing Correctness

*For any* comma-separated string of alphanumeric tokens, parsing SHALL produce a list of uppercase, stripped symbols matching the input tokens in order, with empty tokens removed.

**Validates: Requirements 1.2, 1.3**

### Property 2: Kline Parsing Correctness

*For any* valid Binance kline array (list of lists with numeric values at indices 0-5), parsing SHALL produce a list of candle dicts where each dict contains timestamp (int, seconds), open, high, low, close, volume (all float), with timestamp equal to `item[0] // 1000` and numeric fields equal to `float(item[i])` for the corresponding indices.

**Validates: Requirements 2.3, 3.2**

### Property 3: MA200 Signal Strength Correctness

*For any* list of 200+ daily candles with positive close prices and any max_distance > 0, the MA200 distance analyzer SHALL produce: strength = 0.0 when close >= mean(closes), and strength = `min(1.0, abs((close - MA200) / MA200) / max_distance)` when close < mean(closes). The result SHALL always be in [0.0, 1.0].

**Validates: Requirements 5.1, 5.2, 5.3, 5.4**

### Property 4: Weekly RSI Signal Strength Correctness

*For any* list of 16+ weekly candles with positive close prices and valid parameters (0 < extreme < threshold < 100), the weekly RSI analyzer SHALL produce: strength = 0.0 when RSI >= threshold, and strength = `min(1.0, (threshold - rsi) / (threshold - extreme))` when RSI < threshold. The result SHALL always be in [0.0, 1.0].

**Validates: Requirements 6.1, 6.2, 6.3**

### Property 5: Volatility Compression Signal Strength Correctness

*For any* list of 60+ daily candles with positive close prices and percentile_threshold in (0, 1], the volatility compression analyzer SHALL produce: strength = 0.0 when the current volatility percentile >= threshold, and strength = `min(1.0, (threshold - percentile) / threshold)` when percentile < threshold. The result SHALL always be in [0.0, 1.0].

**Validates: Requirements 7.1, 7.2, 7.3, 7.4**

### Property 6: Funding Trend Signal Strength Correctness

*For any* list of funding rate entries spanning 30+ days and valid parameters (extreme < threshold), the funding trend analyzer SHALL produce: strength = 0.0 when avg_rate >= threshold, and strength = `min(1.0, (threshold - avg_rate) / (threshold - extreme))` when avg_rate < threshold. The result SHALL always be in [0.0, 1.0].

**Validates: Requirements 8.1, 8.2, 8.3**

### Property 7: ATH Drawdown Signal Strength Correctness

*For any* list of daily candles with positive high and close prices and valid parameters (0 <= drawdown_min < drawdown_max <= 1), the ATH drawdown analyzer SHALL produce: strength = 0.0 when drawdown <= drawdown_min, and strength = `min(1.0, (drawdown - drawdown_min) / (drawdown_max - drawdown_min))` when drawdown > drawdown_min, where drawdown = `(max(highs) - close) / max(highs)`. The result SHALL always be in [0.0, 1.0].

**Validates: Requirements 9.1, 9.2, 9.3, 9.4**

### Property 8: Confluence Score Output Range

*For any* set of signal results where each strength is in [0.0, 1.0] and all weights are non-negative with at least one weight > 0, the MacroConfluenceScorer SHALL produce a score in [0.0, 1.0] inclusive.

**Validates: Requirements 10.1, 10.3**

### Property 9: Confluence Score Zero and Max Boundaries

*For any* valid weight configuration (all non-negative, at least one > 0) and any subset of available signals: when all available signal strengths are 0.0, the score SHALL be exactly 0.0; when all available signal strengths are 1.0, the score SHALL be exactly 1.0.

**Validates: Requirements 10.4, 10.5**

### Property 10: Confluence Score Excludes Unavailable Signals

*For any* set of signal inputs where some signals are marked unavailable (available=False), the MacroConfluenceScorer SHALL compute the score using only available signals' strengths and weights, producing the same result as if the unavailable signals were never provided.

**Validates: Requirements 10.1, 10.6**

### Property 11: Alert Cooldown Enforcement

*For any* asset with a recorded last_alert_ts and any eval_timestamp, the should_alert function SHALL return False when `(eval_timestamp - last_alert_ts) < 30 * 86400`, and SHALL return True (if score meets threshold) when `(eval_timestamp - last_alert_ts) >= 30 * 86400`.

**Validates: Requirements 13.2, 13.3**

### Property 12: State Persistence Round-Trip

*For any* valid MacroState object (score in [0.0, 1.0], signal_available with boolean values, timestamps as non-negative integers or None), serializing to JSON and deserializing SHALL produce an equivalent MacroState with all fields preserved.

**Validates: Requirements 14.1, 14.2**

### Property 13: Signal Strength Monotonicity

*For any* analyzer and two inputs that differ only in the "extremeness" of the measured condition (e.g., price further below MA200, lower RSI, lower volatility percentile, more negative funding rate, larger drawdown), the analyzer with the more extreme input SHALL produce a strength greater than or equal to the less extreme input.

**Validates: Requirements 5.4, 6.3, 7.4, 8.3, 9.4**

### Property 14: Configuration Validation Rejects Invalid Inputs

*For any* MACRO_CONFLUENCE_THRESHOLD value outside [0.1, 0.95], or any weight configuration where all weights are zero, or any negative weight, MacroConfig construction SHALL raise a validation error.

**Validates: Requirements 10.7, 11.2, 15.3, 15.4**

## Testing Strategy

### Property-Based Tests (Hypothesis)

**Library:** `hypothesis` (already in project dependencies)
**Minimum iterations:** 100 per property (configured via `@settings(max_examples=100)`)
**Tag format:** Comment referencing design property, e.g., `# Feature: macro-bottom-detector, Property 3: MA200 Signal Strength Correctness`

**Test file structure:**
```
tests/
├── test_macro_detector_properties.py    # Properties 1-14 (pure function tests)
├── test_macro_detector_unit.py          # Example-based unit tests
└── test_macro_detector_integration.py   # Integration tests (mocked I/O)
```

**Custom Hypothesis strategies:**
- `valid_daily_candles(min_count, max_count)` — generates lists of candle dicts with positive OHLCV
- `valid_weekly_candles(min_count, max_count)` — same format, fewer entries
- `valid_funding_rates(min_entries, max_entries)` — generates funding rate entry lists
- `valid_macro_weights()` — generates 5 non-negative weights with at least one > 0
- `valid_macro_state()` — generates MacroState instances for round-trip testing

### Unit Tests (Example-Based)

- **Edge cases:** Insufficient data for each analyzer, zero-price candles, empty lists
- **Configuration validation:** All invalid config combinations
- **Boundary conditions:** Exact threshold values, exact 30-day cooldown boundary
- **Signal unavailability:** Each signal individually unavailable, all unavailable

### Integration Tests (Mocked I/O)

- **Data fetching:** Mocked HTTP responses for daily/weekly candles and funding rates
- **Parallel evaluation:** Verify asyncio.gather evaluates all assets
- **Error isolation:** One asset failure doesn't affect others
- **CLI commands:** `--macro tick`, `--macro run` (single iteration), `--macro status`
- **Telegram notifications:** Verify alert format, cooldown suppression, credential-missing handling
- **State persistence:** Atomic write, load-after-crash, fresh-start scenarios
