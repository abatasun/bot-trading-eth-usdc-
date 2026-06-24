"""Bearish Divergence Analyzer for the Altcoin Top Detector.

Detects bearish divergence: price makes a higher high while RSI makes a lower
high, indicating weakening momentum. Also checks volume divergence for a
strength multiplier. Pure function — no I/O.
"""

from __future__ import annotations

import time
from typing import Any

from src.bottom_detector.models import SignalResult


def _compute_rsi(closes: list[float], period: int = 14) -> list[float]:
    """Compute RSI using Wilder smoothing method.

    Returns a list of RSI values the same length as closes.
    The first `period` values are computed using simple average for seeding,
    then Wilder smoothing is applied for subsequent values.
    """
    if len(closes) < period + 1:
        return []

    rsi_values: list[float] = []

    # Calculate price changes
    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]

    # Seed: simple average of first `period` gains and losses
    gains = [max(d, 0.0) for d in deltas[:period]]
    losses = [abs(min(d, 0.0)) for d in deltas[:period]]

    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period

    # RSI for the first complete period (index = period in closes)
    # Pad with 0.0 for indices 0..period-1 (not enough data)
    rsi_values = [0.0] * period

    if avg_loss == 0.0:
        rsi_values.append(100.0)
    else:
        rs = avg_gain / avg_loss
        rsi_values.append(100.0 - 100.0 / (1.0 + rs))

    # Wilder smoothing for remaining values
    for i in range(period, len(deltas)):
        delta = deltas[i]
        gain = max(delta, 0.0)
        loss = abs(min(delta, 0.0))

        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period

        if avg_loss == 0.0:
            rsi_values.append(100.0)
        else:
            rs = avg_gain / avg_loss
            rsi_values.append(100.0 - 100.0 / (1.0 + rs))

    return rsi_values


def _find_pivot_highs(values: list[float], lookback: int) -> list[int]:
    """Find pivot high indices in a series.

    A bar at index i is a pivot high if its value is >= all values within
    `lookback` bars on each side (i.e., values[i-lookback:i] and
    values[i+1:i+lookback+1]).

    Args:
        values: The data series to scan.
        lookback: Number of bars to check on each side.

    Returns:
        List of indices where pivot highs occur, in ascending order.
    """
    pivots: list[int] = []

    for i in range(lookback, len(values) - lookback):
        is_pivot = True
        current = values[i]

        # Check left side
        for j in range(i - lookback, i):
            if values[j] > current:
                is_pivot = False
                break

        if not is_pivot:
            continue

        # Check right side
        for j in range(i + 1, i + lookback + 1):
            if values[j] > current:
                is_pivot = False
                break

        if is_pivot:
            pivots.append(i)

    return pivots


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

    Args:
        candles_4h: List of candle dicts with 'high', 'close', 'volume' keys.
        rsi_period: Period for RSI calculation (default 14).
        pivot_lookback: Bars on each side to confirm a swing high (default 5).
        divergence_window: Max bars from end to look for divergence (default 20).
        max_rsi_decline: RSI decline that saturates strength to 1.0 (default 15.0).
        min_bars: Minimum number of bars required (default 50).

    Returns:
        SignalResult with signal_type="bearish_divergence".
    """
    eval_ts = int(time.time())

    # Validate: insufficient data
    if len(candles_4h) < min_bars:
        return SignalResult(
            signal_type="bearish_divergence",
            strength=0.0,
            available=False,
            status="insufficient_data",
            timestamp=eval_ts,
            metadata={"bars_provided": len(candles_4h), "min_bars_required": min_bars},
        )

    # Extract price data
    highs = [float(c["high"]) for c in candles_4h]
    closes = [float(c["close"]) for c in candles_4h]
    volumes = [float(c.get("volume", 0.0)) for c in candles_4h]

    # Validate: positive prices
    if any(p <= 0 for p in closes) or any(p <= 0 for p in highs):
        return SignalResult(
            signal_type="bearish_divergence",
            strength=0.0,
            available=False,
            status="invalid_data",
            timestamp=eval_ts,
            metadata={"reason": "non-positive price detected"},
        )

    # Compute RSI on close prices
    rsi_values = _compute_rsi(closes, rsi_period)

    if len(rsi_values) < len(candles_4h):
        return SignalResult(
            signal_type="bearish_divergence",
            strength=0.0,
            available=False,
            status="insufficient_data",
            timestamp=eval_ts,
            metadata={"reason": "not enough data for RSI calculation"},
        )

    # Find pivot highs in price (using 'high' values)
    price_pivot_indices = _find_pivot_highs(highs, pivot_lookback)

    # Find pivot highs in RSI
    rsi_pivot_indices = _find_pivot_highs(rsi_values, pivot_lookback)

    # Filter pivot highs within the divergence window from the end
    n = len(candles_4h)
    window_start = n - divergence_window

    # Get price pivot highs within the window
    price_pivots_in_window = [
        idx for idx in price_pivot_indices if idx >= window_start
    ]

    # Need at least 2 price pivot highs to detect divergence
    if len(price_pivots_in_window) < 2:
        return SignalResult(
            signal_type="bearish_divergence",
            strength=0.0,
            available=True,
            status="no_divergence",
            timestamp=eval_ts,
            metadata={
                "reason": "fewer than 2 price pivot highs in window",
                "price_pivots_in_window": len(price_pivots_in_window),
            },
        )

    # Take the most recent two price pivot highs
    older_price_idx = price_pivots_in_window[-2]
    newer_price_idx = price_pivots_in_window[-1]

    # Check if they form a higher high (newer > older)
    if highs[newer_price_idx] <= highs[older_price_idx]:
        return SignalResult(
            signal_type="bearish_divergence",
            strength=0.0,
            available=True,
            status="no_divergence",
            timestamp=eval_ts,
            metadata={
                "reason": "no higher high in price",
                "older_high": highs[older_price_idx],
                "newer_high": highs[newer_price_idx],
            },
        )

    # Get RSI values at those price pivot positions
    rsi_at_older = rsi_values[older_price_idx]
    rsi_at_newer = rsi_values[newer_price_idx]

    # Check for bearish divergence: RSI lower high (newer RSI < older RSI)
    if rsi_at_newer >= rsi_at_older:
        return SignalResult(
            signal_type="bearish_divergence",
            strength=0.0,
            available=True,
            status="no_divergence",
            timestamp=eval_ts,
            metadata={
                "reason": "no RSI lower high (no bearish divergence)",
                "rsi_at_older_high": rsi_at_older,
                "rsi_at_newer_high": rsi_at_newer,
            },
        )

    # Bearish divergence detected!
    rsi_decline = rsi_at_older - rsi_at_newer
    strength = min(1.0, rsi_decline / max_rsi_decline)

    # Volume divergence check: newer price high has lower volume than older
    vol_at_older = volumes[older_price_idx]
    vol_at_newer = volumes[newer_price_idx]
    volume_divergence = vol_at_newer < vol_at_older

    if volume_divergence:
        strength = min(1.0, strength * 1.3)

    return SignalResult(
        signal_type="bearish_divergence",
        strength=strength,
        available=True,
        status="ok",
        timestamp=eval_ts,
        metadata={
            "older_price_high_idx": older_price_idx,
            "newer_price_high_idx": newer_price_idx,
            "older_price_high": highs[older_price_idx],
            "newer_price_high": highs[newer_price_idx],
            "rsi_at_older_high": rsi_at_older,
            "rsi_at_newer_high": rsi_at_newer,
            "rsi_decline": rsi_decline,
            "volume_divergence": volume_divergence,
            "vol_at_older": vol_at_older,
            "vol_at_newer": vol_at_newer,
        },
    )
