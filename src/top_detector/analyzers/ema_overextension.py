"""EMA Overextension Analyzer for the Altcoin Top Detector.

Measures how far price is above EMA50 to detect overextended conditions
that are prone to correction. Pure function — no I/O.
"""

from __future__ import annotations

import time
from typing import Any

from src.bottom_detector.models import SignalResult


def _compute_ema(closes: list[float], period: int) -> list[float]:
    """Compute Exponential Moving Average using standard EMA formula.

    EMA[0] = closes[0] (seed with first value)
    EMA[i] = close[i] * multiplier + EMA[i-1] * (1 - multiplier)
    where multiplier = 2 / (period + 1)
    """
    if not closes:
        return []

    multiplier = 2.0 / (period + 1)
    ema_values = [closes[0]]

    for i in range(1, len(closes)):
        ema_val = closes[i] * multiplier + ema_values[i - 1] * (1 - multiplier)
        ema_values.append(ema_val)

    return ema_values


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

    Args:
        candles_4h: List of candle dicts with at least 'close' key (float).
        ema_period: Period for EMA calculation (default 50).
        min_threshold_pct: Minimum overextension % to trigger signal (default 8.0).
        max_threshold_pct: Overextension % at which signal saturates (default 20.0).
        min_bars: Minimum number of bars required (default 60).

    Returns:
        SignalResult with signal_type="ema_overextension".
    """
    eval_ts = int(time.time())

    # Validate: insufficient data
    if len(candles_4h) < min_bars:
        return SignalResult(
            signal_type="ema_overextension",
            strength=0.0,
            available=False,
            status="insufficient_data",
            timestamp=eval_ts,
            metadata={"bars_provided": len(candles_4h), "min_bars_required": min_bars},
        )

    # Extract close prices
    closes = [float(c["close"]) for c in candles_4h]

    # Validate: positive prices
    if any(p <= 0 for p in closes):
        return SignalResult(
            signal_type="ema_overextension",
            strength=0.0,
            available=False,
            status="invalid_data",
            timestamp=eval_ts,
            metadata={"reason": "non-positive close price detected"},
        )

    # Compute EMA
    ema_values = _compute_ema(closes, ema_period)

    # Use the latest close and EMA value
    latest_close = closes[-1]
    latest_ema = ema_values[-1]

    # Calculate overextension percentage
    overextension_pct = (latest_close - latest_ema) / latest_ema * 100.0

    # Determine strength
    if overextension_pct <= 0:
        # Price is at or below EMA — no overextension
        strength = 0.0
        status = "below_ema"
    elif overextension_pct < min_threshold_pct:
        # Overextension exists but below minimum threshold
        strength = 0.0
        status = "ok"
    else:
        # Linear scaling between min_threshold and max_threshold, capped at 1.0
        strength = min(
            1.0,
            (overextension_pct - min_threshold_pct)
            / (max_threshold_pct - min_threshold_pct),
        )
        status = "ok"

    return SignalResult(
        signal_type="ema_overextension",
        strength=strength,
        available=True,
        status=status,
        timestamp=eval_ts,
        metadata={
            "close": latest_close,
            "ema50": latest_ema,
            "overextension_pct": overextension_pct,
            "min_threshold_pct": min_threshold_pct,
            "max_threshold_pct": max_threshold_pct,
        },
    )
