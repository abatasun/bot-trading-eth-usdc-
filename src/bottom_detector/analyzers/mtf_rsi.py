"""Multi-Timeframe RSI Divergence Confluence Analyzer — pure function, no I/O.

Evaluates RSI bullish divergence independently on three timeframes (4H, daily,
weekly) and produces a signal strength based on how many timeframes confirm
divergence within a configurable alignment window.

Key design decisions:
- Accepts only 4H candles; resamples to daily (UTC day boundaries) and weekly
  (Monday-start boundaries) internally.
- Uses Wilder smoothing (alpha = 1/period) for RSI, consistent with the
  existing RSI divergence detector.
- Pivot detection uses <= for lows (inclusive comparison).
- Bullish divergence: price makes a lower-low while RSI makes a higher-low.
- Configurable pivot bars per timeframe: 5 for 4H, 3 for daily, 2 for weekly.
- Signal strength mapping: 0 TF=0.0, 1 TF=0.3, 2 TF=0.6, 3 TF=1.0.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import numpy as np

from src.bottom_detector.models import SignalResult


# ── Constants ─────────────────────────────────────────────────────────────

_STRENGTH_MAP: dict[int, float] = {0: 0.0, 1: 0.3, 2: 0.6, 3: 1.0}

_SECONDS_PER_4H = 4 * 3600
_SECONDS_PER_DAY = 86400


# ── Public API ────────────────────────────────────────────────────────────


def analyze_mtf_rsi(
    candles_4h: list[dict[str, Any]],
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
    """Evaluate multi-timeframe RSI bullish divergence confluence.

    Parameters
    ----------
    candles_4h : list[dict]
        4-hour OHLCV candles. Each dict has keys: open, high, low, close,
        volume, timestamp (unix seconds).
    rsi_period : int
        RSI calculation period (default 14).
    pivot_bars_4h : int
        Bars on each side for pivot detection on 4H (default 5).
    pivot_bars_daily : int
        Bars on each side for pivot detection on daily (default 3).
    pivot_bars_weekly : int
        Bars on each side for pivot detection on weekly (default 2).
    alignment_window_days : int
        Maximum days between divergence pivot and eval_timestamp for a
        timeframe to count as confirming (default 3).
    min_bars_4h : int
        Minimum 4H bars required (default 50).
    min_bars_daily : int
        Minimum daily bars required (default 30).
    min_bars_weekly : int
        Minimum weekly bars required (default 20).
    eval_timestamp : int
        Unix timestamp at which to evaluate (used for alignment window).

    Returns
    -------
    SignalResult
        Signal with strength based on confirming timeframe count.
    """
    # ── Input validation ──────────────────────────────────────────────
    if not candles_4h:
        return SignalResult(
            signal_type="mtf_rsi",
            strength=0.0,
            available=False,
            status="insufficient_data",
            timestamp=eval_timestamp,
            metadata={"excluded_timeframes": ["4h", "daily", "weekly"]},
        )

    # Validate candle data
    for c in candles_4h:
        if (
            c.get("open", 0) <= 0
            or c.get("high", 0) <= 0
            or c.get("low", 0) <= 0
            or c.get("close", 0) <= 0
        ):
            return SignalResult(
                signal_type="mtf_rsi",
                strength=0.0,
                available=False,
                status="invalid_data",
                timestamp=eval_timestamp,
                metadata={"error": "non-positive price values"},
            )
        if c.get("high", 0) < c.get("low", 0):
            return SignalResult(
                signal_type="mtf_rsi",
                strength=0.0,
                available=False,
                status="invalid_data",
                timestamp=eval_timestamp,
                metadata={"error": "high < low"},
            )
        if c.get("volume", 0) < 0:
            return SignalResult(
                signal_type="mtf_rsi",
                strength=0.0,
                available=False,
                status="invalid_data",
                timestamp=eval_timestamp,
                metadata={"error": "negative volume"},
            )

    # ── Resample to daily and weekly ──────────────────────────────────
    daily_candles = _resample_4h_to_daily(candles_4h)
    weekly_candles = _resample_4h_to_weekly(candles_4h)

    # ── Evaluate each timeframe ───────────────────────────────────────
    alignment_window_seconds = alignment_window_days * _SECONDS_PER_DAY

    confirming_timeframes: list[str] = []
    excluded_timeframes: list[str] = []
    divergence_timestamps: dict[str, int] = {}

    # 4H timeframe
    div_ts_4h = _detect_divergence_on_timeframe(
        candles_4h, rsi_period, pivot_bars_4h, min_bars_4h
    )
    if div_ts_4h is None:
        excluded_timeframes.append("4h")
    elif div_ts_4h == 0:
        pass  # No divergence detected, not excluded
    else:
        if (eval_timestamp - div_ts_4h) <= alignment_window_seconds:
            confirming_timeframes.append("4h")
            divergence_timestamps["4h"] = div_ts_4h

    # Daily timeframe
    div_ts_daily = _detect_divergence_on_timeframe(
        daily_candles, rsi_period, pivot_bars_daily, min_bars_daily
    )
    if div_ts_daily is None:
        excluded_timeframes.append("daily")
    elif div_ts_daily == 0:
        pass  # No divergence detected
    else:
        if (eval_timestamp - div_ts_daily) <= alignment_window_seconds:
            confirming_timeframes.append("daily")
            divergence_timestamps["daily"] = div_ts_daily

    # Weekly timeframe
    div_ts_weekly = _detect_divergence_on_timeframe(
        weekly_candles, rsi_period, pivot_bars_weekly, min_bars_weekly
    )
    if div_ts_weekly is None:
        excluded_timeframes.append("weekly")
    elif div_ts_weekly == 0:
        pass  # No divergence detected
    else:
        if (eval_timestamp - div_ts_weekly) <= alignment_window_seconds:
            confirming_timeframes.append("weekly")
            divergence_timestamps["weekly"] = div_ts_weekly

    # ── Check if all timeframes excluded ──────────────────────────────
    if len(excluded_timeframes) == 3:
        return SignalResult(
            signal_type="mtf_rsi",
            strength=0.0,
            available=False,
            status="insufficient_data",
            timestamp=eval_timestamp,
            metadata={"excluded_timeframes": excluded_timeframes},
        )

    # ── Map confirming count to signal strength ───────────────────────
    count = len(confirming_timeframes)
    strength = _STRENGTH_MAP.get(count, 1.0)

    # Determine status
    if count == 0:
        status = "no_divergence"
    else:
        status = "ok"

    metadata: dict[str, Any] = {
        "confirming_timeframes": confirming_timeframes,
        "divergence_timestamps": divergence_timestamps,
        "excluded_timeframes": excluded_timeframes,
        "confirming_count": count,
    }

    return SignalResult(
        signal_type="mtf_rsi",
        strength=strength,
        available=True,
        status=status,
        timestamp=eval_timestamp,
        metadata=metadata,
    )


# ── Internal Helpers ──────────────────────────────────────────────────────


def _compute_rsi(closes: np.ndarray, period: int = 14) -> np.ndarray:
    """Compute RSI using Wilder smoothing.

    Returns an array of the same length as closes. Values before
    2×period are NaN (warmup).
    """
    n = len(closes)
    min_candles = 2 * period
    rsi_out = np.full(n, np.nan, dtype=np.float64)

    if n < min_candles:
        return rsi_out

    deltas = np.diff(closes)
    gains = np.maximum(deltas, 0.0)
    losses = np.maximum(-deltas, 0.0)

    # First average: simple mean of first `period` changes
    avg_gain = float(np.sum(gains[:period])) / period
    avg_loss = float(np.sum(losses[:period])) / period

    # Wilder smoothing for subsequent values
    pm1 = period - 1
    for i in range(period, n - 1):
        avg_gain = (avg_gain * pm1 + gains[i]) / period
        avg_loss = (avg_loss * pm1 + losses[i]) / period

        candle_idx = i + 1  # RSI at candle index i+1
        if candle_idx >= min_candles:
            if avg_loss == 0.0:
                rsi_out[candle_idx] = 100.0
            else:
                rs = avg_gain / avg_loss
                rsi_out[candle_idx] = 100.0 - (100.0 / (1.0 + rs))

    return rsi_out


def _find_pivot_lows(values: np.ndarray, pivot_bars: int) -> list[int]:
    """Find indices of pivot lows.

    A value is a pivot low when it is <= the `pivot_bars` values on each side.
    """
    n = len(values)
    pivots: list[int] = []

    for i in range(pivot_bars, n - pivot_bars):
        left = values[i - pivot_bars : i]
        right = values[i + 1 : i + pivot_bars + 1]
        if np.all(values[i] <= left) and np.all(values[i] <= right):
            pivots.append(i)

    return pivots


def _detect_divergence_on_timeframe(
    candles: list[dict[str, Any]],
    rsi_period: int,
    pivot_bars: int,
    min_bars: int,
) -> int | None:
    """Detect bullish divergence on a single timeframe.

    Returns
    -------
    int | None
        - None if insufficient data (timeframe should be excluded)
        - 0 if no divergence detected
        - Unix timestamp of the most recent divergence pivot if detected
    """
    if len(candles) < min_bars:
        return None

    # Need at least 2*rsi_period bars for RSI warmup
    if len(candles) < 2 * rsi_period:
        return None

    closes = np.array([c["close"] for c in candles], dtype=np.float64)
    lows = np.array([c["low"] for c in candles], dtype=np.float64)

    # Compute RSI
    rsi = _compute_rsi(closes, rsi_period)

    # Find pivot lows in price (using candle lows)
    price_pivot_indices = _find_pivot_lows(lows, pivot_bars)

    # Find pivot lows in RSI (only in valid/non-NaN region)
    valid_mask = ~np.isnan(rsi)
    if not np.any(valid_mask):
        return None

    first_valid = int(np.argmax(valid_mask))
    rsi_valid = rsi[first_valid:]

    rsi_pivot_indices_local = _find_pivot_lows(rsi_valid, pivot_bars)
    rsi_pivot_indices = [i + first_valid for i in rsi_pivot_indices_local]

    # Need at least 2 pivot lows in both price and RSI
    if len(price_pivot_indices) < 2 or len(rsi_pivot_indices) < 2:
        return 0  # Not enough pivots, but data is sufficient — no divergence

    # Check the two most recent price pivot lows for lower-low
    pp1_idx = price_pivot_indices[-2]  # older
    pp2_idx = price_pivot_indices[-1]  # newer (most recent)

    price_lower_low = lows[pp2_idx] < lows[pp1_idx]

    # Check the two most recent RSI pivot lows for higher-low
    rp1_idx = rsi_pivot_indices[-2]  # older
    rp2_idx = rsi_pivot_indices[-1]  # newer (most recent)

    rsi_higher_low = rsi[rp2_idx] > rsi[rp1_idx]

    if price_lower_low and rsi_higher_low:
        # Return the timestamp of the most recent price pivot (the confirming pivot)
        return int(candles[pp2_idx]["timestamp"])

    return 0  # No divergence


def _resample_4h_to_daily(candles_4h: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Resample 4H candles to daily candles using UTC day boundaries.

    Each daily candle aggregates all 4H candles whose timestamp falls
    within the same UTC day (00:00:00 to 23:59:59).

    Daily candle properties:
    - open: first 4H open of the day
    - high: max of constituent 4H highs
    - low: min of constituent 4H lows
    - close: last 4H close of the day
    - volume: sum of constituent 4H volumes
    - timestamp: start of the UTC day (midnight)
    """
    if not candles_4h:
        return []

    # Group candles by UTC day
    day_groups: dict[int, list[dict[str, Any]]] = {}

    for candle in candles_4h:
        ts = candle["timestamp"]
        # Floor to UTC day start
        day_start = (ts // _SECONDS_PER_DAY) * _SECONDS_PER_DAY
        if day_start not in day_groups:
            day_groups[day_start] = []
        day_groups[day_start].append(candle)

    # Build daily candles sorted by day
    daily: list[dict[str, Any]] = []
    for day_start in sorted(day_groups.keys()):
        group = day_groups[day_start]
        # Sort by timestamp within the day to ensure correct open/close
        group.sort(key=lambda c: c["timestamp"])

        daily.append({
            "open": group[0]["open"],
            "high": max(c["high"] for c in group),
            "low": min(c["low"] for c in group),
            "close": group[-1]["close"],
            "volume": sum(c["volume"] for c in group),
            "timestamp": day_start,
        })

    return daily


def _resample_4h_to_weekly(candles_4h: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Resample 4H candles to weekly candles using Monday-start boundaries.

    Each weekly candle aggregates all 4H candles from Monday 00:00:00 UTC
    through Sunday 23:59:59 UTC.

    Weekly candle properties:
    - open: first 4H open of the week
    - high: max of constituent 4H highs
    - low: min of constituent 4H lows
    - close: last 4H close of the week
    - volume: sum of constituent 4H volumes
    - timestamp: Monday 00:00:00 UTC of that week
    """
    if not candles_4h:
        return []

    # Group candles by ISO week (Monday-start)
    week_groups: dict[int, list[dict[str, Any]]] = {}

    for candle in candles_4h:
        ts = candle["timestamp"]
        week_start = _get_monday_start(ts)
        if week_start not in week_groups:
            week_groups[week_start] = []
        week_groups[week_start].append(candle)

    # Build weekly candles sorted by week
    weekly: list[dict[str, Any]] = []
    for week_start in sorted(week_groups.keys()):
        group = week_groups[week_start]
        group.sort(key=lambda c: c["timestamp"])

        weekly.append({
            "open": group[0]["open"],
            "high": max(c["high"] for c in group),
            "low": min(c["low"] for c in group),
            "close": group[-1]["close"],
            "volume": sum(c["volume"] for c in group),
            "timestamp": week_start,
        })

    return weekly


def _get_monday_start(unix_ts: int) -> int:
    """Get the Monday 00:00:00 UTC timestamp for the week containing unix_ts."""
    from datetime import timedelta

    dt = datetime.fromtimestamp(unix_ts, tz=timezone.utc)
    # weekday(): Monday=0, Sunday=6
    days_since_monday = dt.weekday()
    monday_dt = dt.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(
        days=days_since_monday
    )
    return int(monday_dt.timestamp())
