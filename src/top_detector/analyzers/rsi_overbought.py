"""RSI Overbought Multi-Timeframe Analyzer — pure function, no I/O.

Detects RSI overbought conditions on three timeframes (4H, Daily, Weekly)
and produces a signal strength based on how many timeframes confirm
overbought status.

Key design decisions:
- Accepts only 4H candles; resamples to daily (UTC day boundaries) and weekly
  (Monday-start boundaries) internally.
- Uses Wilder smoothing (alpha = 1/period) for RSI, consistent with the
  existing bottom detector's MTF RSI analyzer.
- Signal strength mapping: 0 TF=0.0, 1 TF=0.3, 2 TF=0.6, 3 TF=1.0.
- Thresholds differ per timeframe: 4H=70, Daily=75, Weekly=80 (defaults).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np

from src.bottom_detector.models import SignalResult


# ── Constants ─────────────────────────────────────────────────────────────

_STRENGTH_MAP: dict[int, float] = {0: 0.0, 1: 0.3, 2: 0.6, 3: 1.0}

_SECONDS_PER_DAY = 86400


# ── Public API ────────────────────────────────────────────────────────────


def analyze_rsi_overbought(
    candles_4h: list[dict[str, Any]],
    *,
    rsi_period: int = 14,
    threshold_4h: float = 70.0,
    threshold_daily: float = 75.0,
    threshold_weekly: float = 80.0,
    min_bars_4h: int = 50,
) -> SignalResult:
    """Detect RSI overbought on 4H, Daily, Weekly timeframes.

    Resamples 4H candles to Daily (UTC day boundaries) and Weekly (Monday-start).
    Counts how many timeframes have RSI above their respective thresholds.
    Signal strength: 0 TF = 0.0, 1 TF = 0.3, 2 TF = 0.6, 3 TF = 1.0.

    Parameters
    ----------
    candles_4h : list[dict]
        4-hour OHLCV candles. Each dict has keys: open, high, low, close,
        volume, timestamp (unix seconds or milliseconds).
    rsi_period : int
        RSI calculation period (default 14).
    threshold_4h : float
        RSI threshold for 4H timeframe (default 70.0).
    threshold_daily : float
        RSI threshold for Daily timeframe (default 75.0).
    threshold_weekly : float
        RSI threshold for Weekly timeframe (default 80.0).
    min_bars_4h : int
        Minimum 4H bars required (default 50).

    Returns
    -------
    SignalResult
        Signal with strength based on confirming timeframe count.
    """
    # Use current time as evaluation timestamp
    eval_ts = int(datetime.now(tz=timezone.utc).timestamp())

    # ── Input validation: insufficient data ───────────────────────────
    if not candles_4h or len(candles_4h) < min_bars_4h:
        return SignalResult(
            signal_type="rsi_overbought",
            strength=0.0,
            available=True,
            status="insufficient_data",
            timestamp=eval_ts,
            metadata={"bars_received": len(candles_4h) if candles_4h else 0},
        )

    # ── Input validation: positive prices ─────────────────────────────
    for c in candles_4h:
        if (
            c.get("open", 0) <= 0
            or c.get("high", 0) <= 0
            or c.get("low", 0) <= 0
            or c.get("close", 0) <= 0
        ):
            return SignalResult(
                signal_type="rsi_overbought",
                strength=0.0,
                available=False,
                status="invalid_data",
                timestamp=eval_ts,
                metadata={"error": "non-positive price values"},
            )

    # ── Normalize timestamps to seconds ───────────────────────────────
    candles = _normalize_timestamps(candles_4h)

    # ── Compute RSI on 4H ─────────────────────────────────────────────
    closes_4h = np.array([c["close"] for c in candles], dtype=np.float64)
    rsi_4h = _compute_rsi(closes_4h, rsi_period)

    # ── Resample to Daily and Weekly ──────────────────────────────────
    daily_candles = _resample_4h_to_daily(candles)
    weekly_candles = _resample_4h_to_weekly(candles)

    # ── Compute RSI on Daily ──────────────────────────────────────────
    rsi_daily_value = None
    if len(daily_candles) >= 2 * rsi_period:
        closes_daily = np.array(
            [c["close"] for c in daily_candles], dtype=np.float64
        )
        rsi_daily = _compute_rsi(closes_daily, rsi_period)
        # Get last valid RSI value
        valid_daily = rsi_daily[~np.isnan(rsi_daily)]
        if len(valid_daily) > 0:
            rsi_daily_value = float(valid_daily[-1])

    # ── Compute RSI on Weekly ─────────────────────────────────────────
    rsi_weekly_value = None
    if len(weekly_candles) >= 2 * rsi_period:
        closes_weekly = np.array(
            [c["close"] for c in weekly_candles], dtype=np.float64
        )
        rsi_weekly = _compute_rsi(closes_weekly, rsi_period)
        # Get last valid RSI value
        valid_weekly = rsi_weekly[~np.isnan(rsi_weekly)]
        if len(valid_weekly) > 0:
            rsi_weekly_value = float(valid_weekly[-1])

    # ── Get latest 4H RSI value ───────────────────────────────────────
    rsi_4h_value = None
    valid_4h = rsi_4h[~np.isnan(rsi_4h)]
    if len(valid_4h) > 0:
        rsi_4h_value = float(valid_4h[-1])

    # ── Count confirming timeframes ───────────────────────────────────
    confirming: list[str] = []

    if rsi_4h_value is not None and rsi_4h_value > threshold_4h:
        confirming.append("4h")
    if rsi_daily_value is not None and rsi_daily_value > threshold_daily:
        confirming.append("daily")
    if rsi_weekly_value is not None and rsi_weekly_value > threshold_weekly:
        confirming.append("weekly")

    count = len(confirming)
    strength = _STRENGTH_MAP[count]

    # ── Build metadata ────────────────────────────────────────────────
    metadata: dict[str, Any] = {
        "confirming_timeframes": confirming,
        "confirming_count": count,
        "rsi_4h": rsi_4h_value,
        "rsi_daily": rsi_daily_value,
        "rsi_weekly": rsi_weekly_value,
        "threshold_4h": threshold_4h,
        "threshold_daily": threshold_daily,
        "threshold_weekly": threshold_weekly,
    }

    status = "ok" if count > 0 else "no_overbought"

    return SignalResult(
        signal_type="rsi_overbought",
        strength=strength,
        available=True,
        status=status,
        timestamp=eval_ts,
        metadata=metadata,
    )


# ── Internal Helpers ──────────────────────────────────────────────────────


def _normalize_timestamps(candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize candle timestamps to Unix seconds.

    If timestamps appear to be in milliseconds (> 1e12), convert to seconds.
    Returns a new list with normalized timestamps (does not mutate input).
    """
    if not candles:
        return []

    # Check if timestamps are in milliseconds
    first_ts = candles[0].get("timestamp", 0)
    is_ms = first_ts > 1e12

    if not is_ms:
        return candles

    return [
        {**c, "timestamp": c["timestamp"] // 1000}
        for c in candles
    ]


def _compute_rsi(closes: np.ndarray, period: int = 14) -> np.ndarray:
    """Compute RSI using Wilder smoothing.

    Returns an array of the same length as closes. Values before
    2×period are NaN (warmup).
    """
    n = len(closes)
    min_candles = period + 1  # need period+1 closes for period deltas
    rsi_out = np.full(n, np.nan, dtype=np.float64)

    if n < min_candles:
        return rsi_out

    deltas = np.diff(closes)
    gains = np.maximum(deltas, 0.0)
    losses = np.maximum(-deltas, 0.0)

    # First average: simple mean of first `period` changes
    avg_gain = float(np.sum(gains[:period])) / period
    avg_loss = float(np.sum(losses[:period])) / period

    # First RSI at index `period`
    if avg_loss == 0.0:
        rsi_out[period] = 100.0
    else:
        rs = avg_gain / avg_loss
        rsi_out[period] = 100.0 - (100.0 / (1.0 + rs))

    # Wilder smoothing for subsequent values
    pm1 = period - 1
    for i in range(period, n - 1):
        avg_gain = (avg_gain * pm1 + gains[i]) / period
        avg_loss = (avg_loss * pm1 + losses[i]) / period

        candle_idx = i + 1  # RSI at candle index i+1
        if avg_loss == 0.0:
            rsi_out[candle_idx] = 100.0
        else:
            rs = avg_gain / avg_loss
            rsi_out[candle_idx] = 100.0 - (100.0 / (1.0 + rs))

    return rsi_out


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
    dt = datetime.fromtimestamp(unix_ts, tz=timezone.utc)
    # weekday(): Monday=0, Sunday=6
    days_since_monday = dt.weekday()
    monday_dt = dt.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(
        days=days_since_monday
    )
    return int(monday_dt.timestamp())
