"""RSI Divergence Backtest Module — historical simulation engine.

Simulates the RSI divergence strategy on historical 5-minute OHLCV data,
applying the same entry/exit logic as the live trading module (detector +
cooldown + full swap). Reports performance metrics including total trades,
win rate, total return, max drawdown, profit factor, and Sharpe ratio.

Data sources:
- Local CSV file (columns: timestamp, open, high, low, close, volume)
- Fetched via OHLCV_Fetcher using start-date / end-date

Fee/slippage model:
- BUY:  effective_price = close * (1 + fee_pct + slippage_pct) = close * 1.008
- SELL: effective_price = close * (1 - fee_pct - slippage_pct) = close * 0.992

Performance optimization:
- RSI is computed ONCE for all candles (O(n) instead of O(n^2)).
- Pivot detection is vectorized ONCE for the entire array using numpy.
- EMA and volume MA are pre-computed once.
- The inner loop only does cheap searchsorted lookups and comparisons.
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

import numpy as np

from src.models import Candle
from src.rsi_divergence.detector import DetectorResult, RSIDivergenceDetector


# ── AI Regime Filter Helpers ──────────────────────────────────────────────


def _aggregate_5m_to_1h(candles: List[Candle]) -> List[Candle]:
    """Aggregate 5-minute candles into 1-hour candles (12 per group).

    Groups by floor(timestamp / 3600) to align to hour boundaries.
    Returns list of 1H candles sorted by timestamp.
    """
    from collections import defaultdict

    hourly: dict[int, List[Candle]] = defaultdict(list)
    for c in candles:
        hour_key = c.ts // 3600
        hourly[hour_key].append(c)

    result: List[Candle] = []
    for hour_key in sorted(hourly.keys()):
        group = hourly[hour_key]
        if len(group) < 6:
            # Skip incomplete hours (need at least half the bars)
            continue
        group.sort(key=lambda x: x.ts)
        result.append(Candle(
            ts=group[0].ts,
            open=group[0].open,
            high=max(c.high for c in group),
            low=min(c.low for c in group),
            close=group[-1].close,
            volume=sum(c.volume for c in group),
        ))
    return result


def _precompute_regime_map(
    candles: List[Candle],
    lookback_bars: int = 100,
) -> dict[int, tuple[str, float]]:
    """Pre-compute regime for each hour boundary in the dataset.

    Returns a dict mapping candle index (in the original 5m array) to
    (regime_value, confidence). Only recomputes every 12 candles (1 hour).

    The regime at index i applies to candles i through i+11.
    """
    from src.ai_agent.regime_detector import RegimeDetector, RegimeDetectorConfig

    # Aggregate to 1H
    candles_1h = _aggregate_5m_to_1h(candles)
    if len(candles_1h) < lookback_bars:
        return {}

    # Build a mapping from hour_key to regime
    config = RegimeDetectorConfig(lookback_bars=lookback_bars)
    detector = RegimeDetector(config=config)

    hour_regime: dict[int, tuple[str, float]] = {}
    for i in range(lookback_bars, len(candles_1h)):
        window = candles_1h[:i + 1]
        result = detector.detect(window)
        hour_key = candles_1h[i].ts // 3600
        hour_regime[hour_key] = (result.regime.value, result.confidence)

    # Map back to 5m candle indices
    regime_map: dict[int, tuple[str, float]] = {}
    for idx, c in enumerate(candles):
        hour_key = c.ts // 3600
        if hour_key in hour_regime:
            regime_map[idx] = hour_regime[hour_key]

    return regime_map


def _ai_regime_allows_signal(
    signal_type: str,
    regime_value: str,
    confidence: float,
    min_confidence: float,
    allow_bullish_regimes: List[str],
    allow_bearish_regimes: List[str],
) -> bool:
    """Check if the AI regime filter allows a signal.

    Returns True if signal is allowed, False if suppressed.
    """
    # Low confidence → don't filter (allow signal through)
    if confidence < min_confidence:
        return True

    # Normalize regime value for comparison
    regime_upper = regime_value.upper()

    if signal_type == "bullish":
        return regime_upper in allow_bullish_regimes
    elif signal_type == "bearish":
        return regime_upper in allow_bearish_regimes

    return True


# ── Data Classes ──────────────────────────────────────────────────────────


@dataclass
class BacktestConfig:
    """Configuration for backtest simulation.

    All numeric parameters have valid ranges enforced by validate_config().
    """

    lookback_candles: int = 1440  # range 100-5000
    rsi_period: int = 14  # range 2-50
    pivot_bars: int = 5  # range 1-20
    fee_pct: float = 0.003  # 0.3%
    slippage_pct: float = 0.005  # 0.5%
    initial_usdc: float = 10000.0
    cooldown_candles: int = 6  # 30 minutes = 6 × 5min candles
    pivot_min_separation: int = 20
    pivot_max_temporal_gap: int = 50
    trend_filter_enabled: bool = False
    trend_ema_fast: int = 50
    trend_ema_slow: int = 200
    volume_filter_enabled: bool = False
    volume_spike_min: float = 1.5
    # AI regime filter
    ai_regime_filter_enabled: bool = False
    ai_min_confidence: float = 0.5
    ai_allow_bullish_regimes: str = "TRENDING_UP,VOLATILE,SIDEWAYS"
    ai_allow_bearish_regimes: str = "TRENDING_DOWN,VOLATILE,SIDEWAYS"

    # ── Strategy Improvement 1: Multi-Timeframe Confirmation ──────────
    mtf_confirmation_enabled: bool = False
    mtf_bullish_rsi_max: float = 40.0  # 1H RSI must be < this for bullish
    mtf_bearish_rsi_min: float = 60.0  # 1H RSI must be > this for bearish

    # ── Strategy Improvement 2: Partial Position Sizing ───────────────
    position_size_pct: float = 1.0  # fraction of available balance per trade (0.0-1.0)

    # ── Strategy Improvement 3: RSI Extreme Zones Only ────────────────
    rsi_extreme_filter_enabled: bool = False
    rsi_extreme_bullish_max: float = 30.0  # only buy when RSI <= this
    rsi_extreme_bearish_min: float = 70.0  # only sell when RSI >= this

    # ── Strategy Improvement 4: Hybrid TP/SL/Trailing Exit ────────────
    hybrid_mode_enabled: bool = False
    hybrid_tp_pct: float = 3.0  # take profit at +3%
    hybrid_sl_pct: float = 2.0  # stop loss at -2%
    hybrid_trailing_activate_pct: float = 1.5  # activate trailing at +1.5%
    hybrid_trailing_offset_pct: float = 1.0  # trail at 1% offset


@dataclass
class BacktestMetrics:
    """Performance metrics from a backtest run."""

    total_trades: int
    win_rate: float  # percentage 0-100
    total_return_pct: float  # percentage
    max_drawdown_pct: float  # percentage (positive number)
    profit_factor: float  # gross_profit / abs(gross_loss)
    sharpe_ratio: float  # annualized


@dataclass
class BacktestTrade:
    """Record of a single round-trip trade in the backtest."""

    entry_candle_idx: int
    exit_candle_idx: int
    direction: str  # "BUY" or "SELL"
    entry_price: float
    exit_price: float
    pnl_pct: float


# ── Validation ────────────────────────────────────────────────────────────


def validate_config(config: BacktestConfig) -> None:
    """Validate config ranges. Raises ValueError with descriptive message."""
    checks = [
        ("lookback_candles", config.lookback_candles, 100, 5000),
        ("rsi_period", config.rsi_period, 2, 50),
        ("pivot_bars", config.pivot_bars, 1, 20),
        ("cooldown_candles", config.cooldown_candles, 1, 100),
        ("pivot_min_separation", config.pivot_min_separation, 1, 500),
        ("pivot_max_temporal_gap", config.pivot_max_temporal_gap, 1, 1000),
    ]

    for name, value, lo, hi in checks:
        if not (lo <= value <= hi):
            raise ValueError(
                f"Parameter '{name}' value {value} is outside valid range "
                f"[{lo}, {hi}]"
            )

    if config.fee_pct < 0:
        raise ValueError(
            f"Parameter 'fee_pct' value {config.fee_pct} must be >= 0"
        )
    if config.slippage_pct < 0:
        raise ValueError(
            f"Parameter 'slippage_pct' value {config.slippage_pct} must be >= 0"
        )
    if config.initial_usdc <= 0:
        raise ValueError(
            f"Parameter 'initial_usdc' value {config.initial_usdc} must be > 0"
        )


# ── CSV Loading ───────────────────────────────────────────────────────────


def load_candles_from_csv(path: str) -> List[Candle]:
    """Load OHLCV candles from CSV file.

    Expected columns: timestamp, open, high, low, close, volume.
    Skips rows with invalid data (non-positive prices, high < low).

    Parameters
    ----------
    path : str
        Path to the CSV file.

    Returns
    -------
    List[Candle]
        List of validated candles sorted by timestamp.

    Raises
    ------
    FileNotFoundError
        If the CSV file does not exist.
    ValueError
        If the CSV file has no valid candles or missing required columns.
    """
    csv_path = Path(path)
    if not csv_path.exists():
        raise FileNotFoundError(f"CSV file not found: {path}")

    candles: List[Candle] = []

    with open(csv_path, "r", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)

        # Validate required columns
        required_cols = {"timestamp", "open", "high", "low", "close", "volume"}
        if reader.fieldnames is None:
            raise ValueError(f"CSV file is empty or has no header: {path}")

        # Normalize column names (strip whitespace, lowercase)
        actual_cols = {col.strip().lower() for col in reader.fieldnames}
        missing = required_cols - actual_cols
        if missing:
            raise ValueError(
                f"CSV file missing required columns: {sorted(missing)}. "
                f"Expected: timestamp, open, high, low, close, volume"
            )

        # Build column name mapping (handle case differences)
        col_map = {}
        for col in reader.fieldnames:
            col_map[col.strip().lower()] = col

        for row in reader:
            try:
                ts = int(float(row[col_map["timestamp"]]))
                o = float(row[col_map["open"]])
                h = float(row[col_map["high"]])
                lo = float(row[col_map["low"]])
                c = float(row[col_map["close"]])
                v = float(row[col_map["volume"]])
            except (ValueError, TypeError, KeyError):
                continue  # skip malformed rows

            # Validate candle data
            if o <= 0 or h <= 0 or lo <= 0 or c <= 0:
                continue
            if h < lo:
                continue
            if not (math.isfinite(o) and math.isfinite(h) and
                    math.isfinite(lo) and math.isfinite(c)):
                continue

            candles.append(Candle(ts=ts, open=o, high=h, low=lo, close=c, volume=v))

    if not candles:
        raise ValueError(f"No valid candles found in CSV file: {path}")

    # Sort by timestamp
    candles.sort(key=lambda c: c.ts)
    return candles


# ── Vectorized Pivot Detection ────────────────────────────────────────────


def _find_all_pivot_highs(values: np.ndarray, pivot_bars: int) -> np.ndarray:
    """Vectorized pivot high detection for entire array.

    Returns boolean array where True = pivot high at that index.
    A value is a pivot high when it is >= the `pivot_bars` values on each side.
    """
    n = len(values)
    pb = pivot_bars
    is_pivot = np.zeros(n, dtype=np.bool_)

    if n < 2 * pb + 1:
        return is_pivot

    result = np.ones(n - 2 * pb, dtype=np.bool_)
    center = values[pb:n - pb]

    for offset in range(1, pb + 1):
        result &= (center >= values[pb - offset:n - pb - offset])
        result &= (center >= values[pb + offset:n - pb + offset])

    is_pivot[pb:n - pb] = result
    return is_pivot


def _find_all_pivot_lows(values: np.ndarray, pivot_bars: int) -> np.ndarray:
    """Vectorized pivot low detection for entire array.

    Returns boolean array where True = pivot low at that index.
    A value is a pivot low when it is <= the `pivot_bars` values on each side.
    """
    n = len(values)
    pb = pivot_bars
    is_pivot = np.zeros(n, dtype=np.bool_)

    if n < 2 * pb + 1:
        return is_pivot

    result = np.ones(n - 2 * pb, dtype=np.bool_)
    center = values[pb:n - pb]

    for offset in range(1, pb + 1):
        result &= (center <= values[pb - offset:n - pb - offset])
        result &= (center <= values[pb + offset:n - pb + offset])

    is_pivot[pb:n - pb] = result
    return is_pivot


# ── Backtest Engine ───────────────────────────────────────────────────────


def run_backtest(candles: List[Candle], config: BacktestConfig) -> BacktestMetrics:
    """Simulate divergence strategy on historical data (optimized).

    Key optimizations:
    - RSI is computed ONCE for all candles (O(n) instead of O(n^2)).
    - Pivot detection is vectorized ONCE for the entire array using numpy.
    - EMA and volume MA are pre-computed once.
    - The inner loop only does cheap searchsorted lookups and comparisons.

    Parameters
    ----------
    candles : List[Candle]
        Historical OHLCV candle data.
    config : BacktestConfig
        Backtest configuration parameters.

    Returns
    -------
    BacktestMetrics
        Performance metrics from the simulation.

    Raises
    ------
    ValueError
        If config is invalid or insufficient data.
    """
    from src.indicators.technical import ema

    # Step 1: Validate config
    validate_config(config)

    # Step 2: Check minimum candles
    warmup = 2 * config.rsi_period
    min_required = warmup + 200
    if len(candles) < min_required:
        raise ValueError(
            f"Insufficient data: got {len(candles)} candles, need at least "
            f"{min_required} ({warmup} warmup + 200 evaluation candles). "
            f"Provide more historical data."
        )

    # ── Pre-compute arrays (O(n) total) ───────────────────────────────
    n_candles = len(candles)
    closes = np.array([c.close for c in candles], dtype=np.float64)
    highs = np.array([c.high for c in candles], dtype=np.float64)
    lows = np.array([c.low for c in candles], dtype=np.float64)
    volumes = np.array([c.volume for c in candles], dtype=np.float64)
    timestamps = np.array([c.ts for c in candles], dtype=np.int64)

    pivot_bars = config.pivot_bars

    # Pre-compute RSI once for entire array
    detector = RSIDivergenceDetector(
        rsi_period=config.rsi_period,
        pivot_bars=pivot_bars,
        lookback_candles=config.lookback_candles,
        pivot_min_separation=config.pivot_min_separation,
        pivot_max_temporal_gap=config.pivot_max_temporal_gap,
    )
    rsi_result = detector.compute_rsi(closes)
    if isinstance(rsi_result, DetectorResult):
        raise ValueError(f"RSI computation failed: {rsi_result.error_message}")
    rsi_full: np.ndarray = rsi_result

    # Pre-compute ALL pivots once (vectorized, O(n))
    price_ph_mask = _find_all_pivot_highs(highs, pivot_bars)
    price_pl_mask = _find_all_pivot_lows(lows, pivot_bars)

    # RSI pivots: detect on valid (non-NaN) portion
    rsi_valid_mask = ~np.isnan(rsi_full)
    rsi_ph_mask = np.zeros(n_candles, dtype=np.bool_)
    rsi_pl_mask = np.zeros(n_candles, dtype=np.bool_)

    if np.any(rsi_valid_mask):
        first_valid = int(np.argmax(rsi_valid_mask))
        rsi_valid_portion = rsi_full[first_valid:]
        rsi_ph_local = _find_all_pivot_highs(rsi_valid_portion, pivot_bars)
        rsi_pl_local = _find_all_pivot_lows(rsi_valid_portion, pivot_bars)
        rsi_ph_mask[first_valid:] = rsi_ph_local
        rsi_pl_mask[first_valid:] = rsi_pl_local
        # Only keep pivots where RSI is actually valid
        rsi_ph_mask &= rsi_valid_mask
        rsi_pl_mask &= rsi_valid_mask

    # Convert boolean masks to sorted index arrays for fast searchsorted
    price_ph_indices = np.where(price_ph_mask)[0]
    price_pl_indices = np.where(price_pl_mask)[0]
    rsi_ph_indices = np.where(rsi_ph_mask)[0]
    rsi_pl_indices = np.where(rsi_pl_mask)[0]

    # Pre-compute trend EMAs if needed
    ema_fast_arr: Optional[np.ndarray] = None
    ema_slow_arr: Optional[np.ndarray] = None
    if config.trend_filter_enabled:
        ema_fast_arr = ema(closes, config.trend_ema_fast)
        ema_slow_arr = ema(closes, config.trend_ema_slow)

    # Pre-compute volume MA (20-bar rolling mean) if needed
    vol_ma_arr: Optional[np.ndarray] = None
    if config.volume_filter_enabled:
        vol_ma_arr = np.full(n_candles, np.nan, dtype=np.float64)
        if n_candles >= 20:
            csum = np.cumsum(volumes)
            vol_ma_arr[19:] = (
                csum[19:] - np.concatenate(([0.0], csum[:n_candles - 20]))
            ) / 20.0

    # Pre-compute AI regime map if needed
    ai_regime_map: Optional[dict[int, tuple[str, float]]] = None
    ai_allow_bullish: Optional[List[str]] = None
    ai_allow_bearish: Optional[List[str]] = None
    if config.ai_regime_filter_enabled:
        ai_regime_map = _precompute_regime_map(candles, lookback_bars=100)
        ai_allow_bullish = [
            s.strip().upper()
            for s in config.ai_allow_bullish_regimes.split(",")
        ]
        ai_allow_bearish = [
            s.strip().upper()
            for s in config.ai_allow_bearish_regimes.split(",")
        ]

    # Pre-compute 1H RSI for Multi-Timeframe Confirmation
    mtf_rsi_map: Optional[dict[int, float]] = None
    if config.mtf_confirmation_enabled:
        candles_1h = _aggregate_5m_to_1h(candles)
        if len(candles_1h) > config.rsi_period:
            closes_1h = np.array([c.close for c in candles_1h], dtype=np.float64)
            # Compute RSI on 1H candles
            mtf_detector = RSIDivergenceDetector(rsi_period=config.rsi_period)
            rsi_1h_result = mtf_detector.compute_rsi(closes_1h)
            if not isinstance(rsi_1h_result, DetectorResult):
                rsi_1h: np.ndarray = rsi_1h_result
                # Build map: 5m candle index -> 1H RSI value
                # Each 1H candle covers a range of 5m candles in the same hour
                mtf_rsi_map = {}
                hour_keys_1h = [c.ts // 3600 for c in candles_1h]
                rsi_by_hour: dict[int, float] = {}
                for h_idx, hk in enumerate(hour_keys_1h):
                    if h_idx < len(rsi_1h) and not np.isnan(rsi_1h[h_idx]):
                        rsi_by_hour[hk] = float(rsi_1h[h_idx])
                # Map each 5m candle to its hour's RSI
                for idx, c in enumerate(candles):
                    hk = c.ts // 3600
                    if hk in rsi_by_hour:
                        mtf_rsi_map[idx] = rsi_by_hour[hk]

    # ── Main simulation loop ──────────────────────────────────────────
    position: str = "usdc"
    usdc_balance: float = config.initial_usdc
    eth_balance: float = 0.0
    last_swap_idx: int = -config.cooldown_candles - 1
    last_signal_pivots: Optional[Tuple[int, int, int, int]] = None

    trades: List[BacktestTrade] = []
    entry_idx: int = 0
    entry_price: float = 0.0
    equity_curve: List[float] = []

    # Partial position sizing state
    position_pct_used: float = 0.0  # how much of balance is in position (0.0-1.0)
    avg_entry_price: float = 0.0  # weighted average entry price
    reserved_usdc: float = 0.0  # USDC held back when partial sizing

    start_idx = max(warmup, pivot_bars * 2 + warmup)
    lookback = config.lookback_candles
    min_sep = config.pivot_min_separation
    max_gap = config.pivot_max_temporal_gap

    for i in range(start_idx, n_candles):
        current_price = closes[i]

        # Calculate current equity
        if position == "usdc":
            equity_curve.append(usdc_balance + reserved_usdc)
        elif position == "eth":
            equity_curve.append(eth_balance * current_price + reserved_usdc)
        else:  # short
            short_pnl = ((avg_entry_price - current_price) / avg_entry_price) if avg_entry_price > 0 else 0
            equity_curve.append(usdc_balance * (1 + short_pnl * position_pct_used))

        # Check cooldown
        if (i - last_swap_idx) < config.cooldown_candles:
            continue

        # Window bounds
        window_start = max(0, i - lookback + 1)
        if (i - window_start + 1) < pivot_bars * 2 + 1:
            continue

        # Find pivots within window [window_start, i] using binary search
        pl_left = np.searchsorted(price_pl_indices, window_start, side='left')
        pl_right = np.searchsorted(price_pl_indices, i, side='right')
        ph_left = np.searchsorted(price_ph_indices, window_start, side='left')
        ph_right = np.searchsorted(price_ph_indices, i, side='right')
        rpl_left = np.searchsorted(rsi_pl_indices, window_start, side='left')
        rpl_right = np.searchsorted(rsi_pl_indices, i, side='right')
        rph_left = np.searchsorted(rsi_ph_indices, window_start, side='left')
        rph_right = np.searchsorted(rsi_ph_indices, i, side='right')

        n_price_pl = pl_right - pl_left
        n_price_ph = ph_right - ph_left
        n_rsi_pl = rpl_right - rpl_left
        n_rsi_ph = rph_right - rph_left

        # ── Check bullish divergence ──────────────────────────────────
        signal_type: Optional[str] = None
        sig_pp1_ts: int = 0
        sig_pp2_ts: int = 0
        sig_rp1_ts: int = 0
        sig_rp2_ts: int = 0

        if n_price_pl >= 2 and n_rsi_pl >= 2:
            pp2 = price_pl_indices[pl_right - 1]  # most recent
            pp1 = price_pl_indices[pl_right - 2]
            rp2 = rsi_pl_indices[rpl_right - 1]
            rp1 = rsi_pl_indices[rpl_right - 2]

            pp2_rel = pp2 - window_start
            pp1_rel = pp1 - window_start
            rp2_rel = rp2 - window_start

            if (lows[pp2] < lows[pp1] and
                rsi_full[rp2] > rsi_full[rp1] and
                (pp2_rel - pp1_rel) >= min_sep and
                abs(pp2_rel - rp2_rel) <= max_gap):
                signal_type = "bullish"
                sig_pp1_ts = int(timestamps[pp1])
                sig_pp2_ts = int(timestamps[pp2])
                sig_rp1_ts = int(timestamps[rp1])
                sig_rp2_ts = int(timestamps[rp2])

        # ── Check bearish divergence ──────────────────────────────────
        bearish_detected = False
        bear_pp1_ts: int = 0
        bear_pp2_ts: int = 0
        bear_rp1_ts: int = 0
        bear_rp2_ts: int = 0
        bear_pp2_rel: int = 0

        if n_price_ph >= 2 and n_rsi_ph >= 2:
            pp2 = price_ph_indices[ph_right - 1]
            pp1 = price_ph_indices[ph_right - 2]
            rp2 = rsi_ph_indices[rph_right - 1]
            rp1 = rsi_ph_indices[rph_right - 2]

            pp2_rel = pp2 - window_start
            pp1_rel = pp1 - window_start
            rp2_rel = rp2 - window_start

            if (highs[pp2] > highs[pp1] and
                rsi_full[rp2] < rsi_full[rp1] and
                (pp2_rel - pp1_rel) >= min_sep and
                abs(pp2_rel - rp2_rel) <= max_gap):
                bearish_detected = True
                bear_pp1_ts = int(timestamps[pp1])
                bear_pp2_ts = int(timestamps[pp2])
                bear_rp1_ts = int(timestamps[rp1])
                bear_rp2_ts = int(timestamps[rp2])
                bear_pp2_rel = pp2_rel

        # Resolve conflicts: if both detected, pick more recent pivot
        if signal_type == "bullish" and bearish_detected:
            bullish_recent = price_pl_indices[pl_right - 1] - window_start
            if bear_pp2_rel >= bullish_recent:
                signal_type = "bearish"
                sig_pp1_ts = bear_pp1_ts
                sig_pp2_ts = bear_pp2_ts
                sig_rp1_ts = bear_rp1_ts
                sig_rp2_ts = bear_rp2_ts
        elif signal_type is None and bearish_detected:
            signal_type = "bearish"
            sig_pp1_ts = bear_pp1_ts
            sig_pp2_ts = bear_pp2_ts
            sig_rp1_ts = bear_rp1_ts
            sig_rp2_ts = bear_rp2_ts

        if signal_type is None:
            continue

        # ── Signal deduplication ──────────────────────────────────────
        current_pivots = (sig_pp1_ts, sig_pp2_ts, sig_rp1_ts, sig_rp2_ts)
        if last_signal_pivots is not None and current_pivots == last_signal_pivots:
            continue

        # ── Apply trend filter ────────────────────────────────────────
        if config.trend_filter_enabled and ema_fast_arr is not None and ema_slow_arr is not None:
            ema_f = ema_fast_arr[i]
            ema_s = ema_slow_arr[i]
            if not (np.isnan(ema_f) or np.isnan(ema_s)):
                if signal_type == "bullish" and ema_f < ema_s:
                    continue
                if signal_type == "bearish" and ema_f > ema_s:
                    continue

        # ── Apply volume filter ───────────────────────────────────────
        if config.volume_filter_enabled and vol_ma_arr is not None:
            vm = vol_ma_arr[i]
            if not np.isnan(vm) and vm > 0:
                if volumes[i] < config.volume_spike_min * vm:
                    continue

        # ── Apply AI regime filter ────────────────────────────────────
        if config.ai_regime_filter_enabled and ai_regime_map is not None:
            regime_info = ai_regime_map.get(i)
            if regime_info is not None:
                regime_val, regime_conf = regime_info
                if not _ai_regime_allows_signal(
                    signal_type,
                    regime_val,
                    regime_conf,
                    config.ai_min_confidence,
                    ai_allow_bullish,  # type: ignore[arg-type]
                    ai_allow_bearish,  # type: ignore[arg-type]
                ):
                    continue

        # ── Apply Multi-Timeframe Confirmation filter ─────────────────
        if config.mtf_confirmation_enabled and mtf_rsi_map is not None:
            mtf_rsi_val = mtf_rsi_map.get(i)
            if mtf_rsi_val is not None:
                if signal_type == "bullish" and mtf_rsi_val >= config.mtf_bullish_rsi_max:
                    continue  # 1H RSI not oversold enough
                if signal_type == "bearish" and mtf_rsi_val <= config.mtf_bearish_rsi_min:
                    continue  # 1H RSI not overbought enough

        # ── Apply RSI Extreme Zones filter ────────────────────────────
        if config.rsi_extreme_filter_enabled:
            current_rsi = rsi_full[i]
            if not np.isnan(current_rsi):
                if signal_type == "bullish" and current_rsi > config.rsi_extreme_bullish_max:
                    continue
                if signal_type == "bearish" and current_rsi < config.rsi_extreme_bearish_min:
                    continue

        # ── Update deduplication state ────────────────────────────────
        last_signal_pivots = current_pivots

        # ── Execute trade based on signal ─────────────────────────────
        size_pct = config.position_size_pct

        if signal_type == "bullish" and (position == "usdc" or (position == "eth" and position_pct_used < 1.0 and size_pct < 1.0)):
            if position == "usdc":
                # Fresh entry
                effective_price = current_price * (1 + config.fee_pct + config.slippage_pct)
                alloc_usdc = usdc_balance * size_pct
                new_eth = alloc_usdc / effective_price
                eth_balance = new_eth
                reserved_usdc = usdc_balance - alloc_usdc
                usdc_balance = 0.0
                position = "eth"
                position_pct_used = size_pct
                avg_entry_price = effective_price
                last_swap_idx = i
                entry_idx = i
                entry_price = effective_price
            elif position == "eth" and size_pct < 1.0:
                # Add to existing position (partial sizing allows multiple entries)
                available_usdc = reserved_usdc
                if available_usdc > 0 and position_pct_used < 1.0:
                    add_pct = min(size_pct, 1.0 - position_pct_used)
                    # add_pct of original balance = add_pct/size_pct of reserved
                    alloc_usdc = available_usdc * min(1.0, add_pct / (1.0 - position_pct_used))
                    effective_price = current_price * (1 + config.fee_pct + config.slippage_pct)
                    new_eth = alloc_usdc / effective_price
                    # Update weighted average entry price
                    total_eth = eth_balance + new_eth
                    avg_entry_price = (eth_balance * avg_entry_price + new_eth * effective_price) / total_eth
                    eth_balance = total_eth
                    reserved_usdc -= alloc_usdc
                    position_pct_used = min(1.0, position_pct_used + add_pct)
                    last_swap_idx = i
                    entry_price = avg_entry_price

        elif signal_type == "bearish" and position == "eth":
            # Close entire long position
            effective_price = current_price * (1 - config.fee_pct - config.slippage_pct)
            usdc_balance = eth_balance * effective_price + reserved_usdc
            eth_balance = 0.0
            reserved_usdc = 0.0
            position = "usdc"
            position_pct_used = 0.0
            last_swap_idx = i

            pnl_pct = ((effective_price - avg_entry_price) / avg_entry_price) * 100
            trades.append(BacktestTrade(
                entry_candle_idx=entry_idx,
                exit_candle_idx=i,
                direction="BUY",
                entry_price=avg_entry_price,
                exit_price=effective_price,
                pnl_pct=pnl_pct,
            ))

        elif signal_type == "bearish" and position == "usdc":
            effective_price = current_price * (1 - config.fee_pct - config.slippage_pct)
            entry_idx = i
            entry_price = effective_price
            avg_entry_price = effective_price
            position = "short"
            position_pct_used = size_pct
            last_swap_idx = i

        elif signal_type == "bullish" and position == "short":
            effective_price = current_price * (1 + config.fee_pct + config.slippage_pct)
            pnl_pct = ((avg_entry_price - effective_price) / avg_entry_price) * 100
            usdc_balance = usdc_balance * (1 + pnl_pct * position_pct_used / 100)
            position = "usdc"
            position_pct_used = 0.0
            last_swap_idx = i

            trades.append(BacktestTrade(
                entry_candle_idx=entry_idx,
                exit_candle_idx=i,
                direction="SELL",
                entry_price=avg_entry_price,
                exit_price=effective_price,
                pnl_pct=pnl_pct,
            ))

        # ── Hybrid Mode: TP/SL/Trailing exit after entry ──────────────
        if config.hybrid_mode_enabled and position in ("eth", "short"):
            # Scan forward from current candle to find exit
            tp_pct = config.hybrid_tp_pct / 100.0
            sl_pct = config.hybrid_sl_pct / 100.0
            trail_activate_pct = config.hybrid_trailing_activate_pct / 100.0
            trail_offset_pct = config.hybrid_trailing_offset_pct / 100.0

            trailing_active = False
            trailing_peak = avg_entry_price if position == "eth" else avg_entry_price

            for j in range(i + 1, n_candles):
                candle_high = highs[j]
                candle_low = lows[j]
                candle_close = closes[j]

                # Track equity during hybrid scan
                if position == "eth":
                    equity_curve.append((eth_balance * candle_close) + reserved_usdc)
                else:
                    short_pnl = ((avg_entry_price - candle_close) / avg_entry_price)
                    equity_curve.append(usdc_balance * (1 + short_pnl * position_pct_used))

                if position == "eth":
                    # Long position exits
                    price_change_high = (candle_high - avg_entry_price) / avg_entry_price
                    price_change_low = (candle_low - avg_entry_price) / avg_entry_price

                    # Check stop loss first (worst case)
                    if price_change_low <= -sl_pct:
                        exit_price_raw = avg_entry_price * (1 - sl_pct)
                        effective_exit = exit_price_raw * (1 - config.fee_pct - config.slippage_pct)
                        pnl_pct = ((effective_exit - avg_entry_price) / avg_entry_price) * 100
                        usdc_balance = eth_balance * effective_exit + reserved_usdc
                        eth_balance = 0.0
                        reserved_usdc = 0.0
                        position = "usdc"
                        position_pct_used = 0.0
                        last_swap_idx = j
                        trades.append(BacktestTrade(entry_candle_idx=entry_idx, exit_candle_idx=j, direction="BUY", entry_price=avg_entry_price, exit_price=effective_exit, pnl_pct=pnl_pct))
                        break

                    # Check take profit
                    if price_change_high >= tp_pct:
                        exit_price_raw = avg_entry_price * (1 + tp_pct)
                        effective_exit = exit_price_raw * (1 - config.fee_pct - config.slippage_pct)
                        pnl_pct = ((effective_exit - avg_entry_price) / avg_entry_price) * 100
                        usdc_balance = eth_balance * effective_exit + reserved_usdc
                        eth_balance = 0.0
                        reserved_usdc = 0.0
                        position = "usdc"
                        position_pct_used = 0.0
                        last_swap_idx = j
                        trades.append(BacktestTrade(entry_candle_idx=entry_idx, exit_candle_idx=j, direction="BUY", entry_price=avg_entry_price, exit_price=effective_exit, pnl_pct=pnl_pct))
                        break

                    # Trailing stop logic
                    if price_change_high >= trail_activate_pct:
                        trailing_active = True
                    if trailing_active:
                        if candle_high > trailing_peak:
                            trailing_peak = candle_high
                        trail_stop = trailing_peak * (1 - trail_offset_pct)
                        if candle_low <= trail_stop:
                            effective_exit = trail_stop * (1 - config.fee_pct - config.slippage_pct)
                            pnl_pct = ((effective_exit - avg_entry_price) / avg_entry_price) * 100
                            usdc_balance = eth_balance * effective_exit + reserved_usdc
                            eth_balance = 0.0
                            reserved_usdc = 0.0
                            position = "usdc"
                            position_pct_used = 0.0
                            last_swap_idx = j
                            trades.append(BacktestTrade(entry_candle_idx=entry_idx, exit_candle_idx=j, direction="BUY", entry_price=avg_entry_price, exit_price=effective_exit, pnl_pct=pnl_pct))
                            break

                else:  # short position
                    price_change_low = (avg_entry_price - candle_low) / avg_entry_price
                    price_change_high_adverse = (candle_high - avg_entry_price) / avg_entry_price

                    # Check stop loss (price goes up for short)
                    if price_change_high_adverse >= sl_pct:
                        exit_price_raw = avg_entry_price * (1 + sl_pct)
                        effective_exit = exit_price_raw * (1 + config.fee_pct + config.slippage_pct)
                        pnl_pct = ((avg_entry_price - effective_exit) / avg_entry_price) * 100
                        usdc_balance = usdc_balance * (1 + pnl_pct * position_pct_used / 100)
                        position = "usdc"
                        position_pct_used = 0.0
                        last_swap_idx = j
                        trades.append(BacktestTrade(entry_candle_idx=entry_idx, exit_candle_idx=j, direction="SELL", entry_price=avg_entry_price, exit_price=effective_exit, pnl_pct=pnl_pct))
                        break

                    # Check take profit (price goes down for short)
                    if price_change_low >= tp_pct:
                        exit_price_raw = avg_entry_price * (1 - tp_pct)
                        effective_exit = exit_price_raw * (1 + config.fee_pct + config.slippage_pct)
                        pnl_pct = ((avg_entry_price - effective_exit) / avg_entry_price) * 100
                        usdc_balance = usdc_balance * (1 + pnl_pct * position_pct_used / 100)
                        position = "usdc"
                        position_pct_used = 0.0
                        last_swap_idx = j
                        trades.append(BacktestTrade(entry_candle_idx=entry_idx, exit_candle_idx=j, direction="SELL", entry_price=avg_entry_price, exit_price=effective_exit, pnl_pct=pnl_pct))
                        break

                    # Trailing stop for short (track lowest price)
                    if price_change_low >= trail_activate_pct:
                        trailing_active = True
                    if trailing_active:
                        if candle_low < trailing_peak:
                            trailing_peak = candle_low
                        trail_stop = trailing_peak * (1 + trail_offset_pct)
                        if candle_high >= trail_stop:
                            effective_exit = trail_stop * (1 + config.fee_pct + config.slippage_pct)
                            pnl_pct = ((avg_entry_price - effective_exit) / avg_entry_price) * 100
                            usdc_balance = usdc_balance * (1 + pnl_pct * position_pct_used / 100)
                            position = "usdc"
                            position_pct_used = 0.0
                            last_swap_idx = j
                            trades.append(BacktestTrade(entry_candle_idx=entry_idx, exit_candle_idx=j, direction="SELL", entry_price=avg_entry_price, exit_price=effective_exit, pnl_pct=pnl_pct))
                            break

            # If hybrid mode closed the position, skip to after the exit candle
            if position == "usdc":
                # The outer loop will continue from i+1, but we already processed
                # candles up to j in the inner loop. We need to advance.
                # We can't easily skip in a for loop, so we set last_swap_idx
                # to prevent re-entry during cooldown.
                pass

    # Close any open position at end
    if position == "eth" and n_candles > 0:
        last_price = closes[-1]
        effective_price = last_price * (1 - config.fee_pct - config.slippage_pct)
        pnl_pct = ((effective_price - avg_entry_price) / avg_entry_price) * 100
        usdc_balance = eth_balance * effective_price + reserved_usdc
        eth_balance = 0.0
        reserved_usdc = 0.0

        trades.append(BacktestTrade(
            entry_candle_idx=entry_idx,
            exit_candle_idx=n_candles - 1,
            direction="BUY",
            entry_price=avg_entry_price,
            exit_price=effective_price,
            pnl_pct=pnl_pct,
        ))
        equity_curve.append(usdc_balance)

    elif position == "short" and n_candles > 0:
        last_price = closes[-1]
        effective_price = last_price * (1 + config.fee_pct + config.slippage_pct)
        pnl_pct = ((avg_entry_price - effective_price) / avg_entry_price) * 100
        usdc_balance = usdc_balance * (1 + pnl_pct * position_pct_used / 100)

        trades.append(BacktestTrade(
            entry_candle_idx=entry_idx,
            exit_candle_idx=n_candles - 1,
            direction="SELL",
            entry_price=avg_entry_price,
            exit_price=effective_price,
            pnl_pct=pnl_pct,
        ))
        equity_curve.append(usdc_balance)

    # Calculate metrics
    metrics = _calculate_metrics(trades, equity_curve, config.initial_usdc)
    return metrics


# ── Metrics Calculation ───────────────────────────────────────────────────


def _calculate_metrics(
    trades: List[BacktestTrade],
    equity_curve: List[float],
    initial_usdc: float,
) -> BacktestMetrics:
    """Calculate performance metrics from trades and equity curve."""
    total_trades = len(trades)

    if total_trades == 0:
        return BacktestMetrics(
            total_trades=0,
            win_rate=0.0,
            total_return_pct=0.0,
            max_drawdown_pct=0.0,
            profit_factor=0.0,
            sharpe_ratio=0.0,
        )

    winning_trades = [t for t in trades if t.pnl_pct >= 0]
    win_rate = (len(winning_trades) / total_trades) * 100

    final_equity = equity_curve[-1] if equity_curve else initial_usdc
    total_return_pct = ((final_equity - initial_usdc) / initial_usdc) * 100

    max_drawdown_pct = _calculate_max_drawdown(equity_curve)

    gross_profit = sum(t.pnl_pct for t in trades if t.pnl_pct > 0)
    gross_loss = sum(t.pnl_pct for t in trades if t.pnl_pct < 0)

    if gross_loss == 0:
        profit_factor = float("inf") if gross_profit > 0 else 0.0
    else:
        profit_factor = gross_profit / abs(gross_loss)

    sharpe_ratio = _calculate_sharpe_ratio(equity_curve)

    return BacktestMetrics(
        total_trades=total_trades,
        win_rate=round(win_rate, 2),
        total_return_pct=round(total_return_pct, 2),
        max_drawdown_pct=round(max_drawdown_pct, 2),
        profit_factor=round(profit_factor, 4) if math.isfinite(profit_factor) else float("inf"),
        sharpe_ratio=round(sharpe_ratio, 4),
    )


def _calculate_max_drawdown(equity_curve: List[float]) -> float:
    """Calculate maximum drawdown percentage from equity curve."""
    if not equity_curve:
        return 0.0

    peak = equity_curve[0]
    max_dd = 0.0

    for equity in equity_curve:
        if equity > peak:
            peak = equity
        if peak > 0:
            dd = (peak - equity) / peak * 100
            if dd > max_dd:
                max_dd = dd

    return max_dd


def _calculate_sharpe_ratio(equity_curve: List[float]) -> float:
    """Calculate annualized Sharpe ratio from equity curve.

    Uses daily returns (aggregated from 5-min equity snapshots).
    Sharpe = mean(daily_returns) / std(daily_returns) * sqrt(365)
    """
    if len(equity_curve) < 2:
        return 0.0

    candles_per_day = 288
    daily_equities: List[float] = []

    for i in range(0, len(equity_curve), candles_per_day):
        end_idx = min(i + candles_per_day, len(equity_curve))
        daily_equities.append(equity_curve[end_idx - 1])

    if len(daily_equities) < 2:
        arr = np.array(equity_curve, dtype=np.float64)
        with np.errstate(divide="ignore", invalid="ignore"):
            returns = np.diff(arr) / arr[:-1]
        returns = returns[np.isfinite(returns)]
        if len(returns) == 0:
            return 0.0
        mean_ret = float(np.mean(returns))
        std_ret = float(np.std(returns, ddof=1)) if len(returns) > 1 else 0.0
        if std_ret == 0:
            return 0.0
        return (mean_ret / std_ret) * math.sqrt(105120)

    daily_arr = np.array(daily_equities, dtype=np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        daily_returns = np.diff(daily_arr) / daily_arr[:-1]
    daily_returns = daily_returns[np.isfinite(daily_returns)]

    if len(daily_returns) == 0:
        return 0.0

    mean_ret = float(np.mean(daily_returns))
    std_ret = float(np.std(daily_returns, ddof=1)) if len(daily_returns) > 1 else 0.0

    if std_ret == 0:
        return 0.0

    return (mean_ret / std_ret) * math.sqrt(365)


# ── Output Formatting ─────────────────────────────────────────────────────


def print_metrics(metrics: BacktestMetrics) -> None:
    """Print formatted summary table to stdout."""
    pf_str = "∞" if metrics.profit_factor == float("inf") else f"{metrics.profit_factor:.4f}"

    print("\n" + "=" * 50)
    print("  RSI DIVERGENCE BACKTEST RESULTS")
    print("=" * 50)
    print(f"  {'Total Trades:':<25} {metrics.total_trades}")
    print(f"  {'Win Rate:':<25} {metrics.win_rate:.2f}%")
    print(f"  {'Total Return:':<25} {metrics.total_return_pct:.2f}%")
    print(f"  {'Max Drawdown:':<25} {metrics.max_drawdown_pct:.2f}%")
    print(f"  {'Profit Factor:':<25} {pf_str}")
    print(f"  {'Sharpe Ratio:':<25} {metrics.sharpe_ratio:.4f}")
    print("=" * 50 + "\n")
