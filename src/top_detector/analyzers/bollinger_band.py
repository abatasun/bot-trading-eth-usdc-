"""Bollinger Band Upper Breach Analyzer for the Altcoin Top Detector.

Detects when price breaches the upper Bollinger Band, indicating
statistically overextended conditions. Pure function — no I/O.
"""

from __future__ import annotations

import time
from typing import Any

from src.bottom_detector.models import SignalResult


def analyze_bollinger_band(
    candles_4h: list[dict[str, Any]],
    *,
    period: int = 20,
    std_multiplier: float = 2.0,
    breach_scale: float = 0.5,
    min_bars: int = 30,
) -> SignalResult:
    """Detect upper Bollinger Band breach.

    Computes Bollinger Bands (SMA ± std_multiplier * std_dev) over the last
    `period` close prices and measures how far the latest close exceeds the
    upper band.

    Args:
        candles_4h: List of candle dicts with at least a "close" key (float > 0).
        period: Number of bars for SMA/std calculation (default 20).
        std_multiplier: Number of standard deviations for band width (default 2.0).
        breach_scale: Scaling factor for breach strength calculation (default 0.5).
        min_bars: Minimum number of candles required (default 30).

    Returns:
        SignalResult with:
          - strength 0.0 when close <= upper_band or edge cases
          - strength in (0.0, 1.0] when close > upper_band
          - status "insufficient_data" when len(candles) < min_bars
          - status "flat_market" when std_dev == 0
          - status "ok" otherwise
    """
    eval_ts = int(time.time())

    # --- Insufficient data check ---
    if len(candles_4h) < min_bars:
        return SignalResult(
            signal_type="bollinger_band",
            strength=0.0,
            available=False,
            status="insufficient_data",
            timestamp=eval_ts,
            metadata={"bars_available": len(candles_4h), "min_bars_required": min_bars},
        )

    # --- Extract close prices for the last `period` bars ---
    close_prices = [float(c["close"]) for c in candles_4h[-period:]]

    # --- Compute SMA (simple moving average) ---
    sma = sum(close_prices) / len(close_prices)

    # --- Compute population standard deviation ---
    variance = sum((p - sma) ** 2 for p in close_prices) / len(close_prices)
    std_dev = variance**0.5

    # --- Flat market check (zero std_dev) ---
    if std_dev == 0.0:
        return SignalResult(
            signal_type="bollinger_band",
            strength=0.0,
            available=True,
            status="flat_market",
            timestamp=eval_ts,
            metadata={
                "sma": sma,
                "std_dev": 0.0,
                "upper_band": sma,
                "band_width": 0.0,
                "close": close_prices[-1],
            },
        )

    # --- Compute Bollinger Band values ---
    upper_band = sma + std_multiplier * std_dev
    band_width = 2.0 * std_multiplier * std_dev

    # --- Get latest close price ---
    close = close_prices[-1]

    # --- Compute signal strength ---
    if close <= upper_band:
        strength = 0.0
    else:
        strength = min(1.0, (close - upper_band) / (band_width * breach_scale))

    return SignalResult(
        signal_type="bollinger_band",
        strength=strength,
        available=True,
        status="ok",
        timestamp=eval_ts,
        metadata={
            "sma": sma,
            "std_dev": std_dev,
            "upper_band": upper_band,
            "band_width": band_width,
            "close": close,
            "breach_amount": max(0.0, close - upper_band),
        },
    )
