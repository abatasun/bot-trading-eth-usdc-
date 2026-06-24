"""Volume Accumulation Analyzer — pure function, no I/O.

Detects high-volume accumulation at depressed prices relative to recent
history. When current bar volume exceeds the moving average by a configurable
multiplier AND price is in the lower percentile of its recent range, the
analyzer emits a signal indicating potential smart-money accumulation.
"""

from __future__ import annotations

import time

from src.bottom_detector.models import SignalResult


def analyze_volume(
    candles: list,
    *,
    volume_ma_period: int = 20,
    price_range_period: int = 100,
    volume_threshold: float = 2.0,
    volume_max_ratio: float = 5.0,
    price_percentile_max: float = 0.25,
) -> SignalResult:
    """Analyze volume accumulation pattern on candle data.

    Pure function — accepts candle data and configuration, returns a
    SignalResult. No I/O performed.

    Each candle can be a dict or dataclass with attributes/keys:
    open, high, low, close, volume, and optionally timestamp (ts).

    Args:
        candles: List of candle objects (dict or dataclass with open, high,
            low, close, volume fields).
        volume_ma_period: Period for volume moving average (default 20).
        price_range_period: Period for price range percentile (default 100).
        volume_threshold: Minimum volume ratio to trigger signal (default 2.0).
        volume_max_ratio: Saturation point for strength calculation (default 5.0).
            Must be greater than volume_threshold.
        price_percentile_max: Maximum price percentile to qualify as
            "depressed" (default 0.25, i.e., lower 25th percentile).

    Returns:
        SignalResult with signal_type="volume" and appropriate strength/status.
    """
    eval_ts = int(time.time())

    # --- Configuration validation ---
    if volume_max_ratio <= volume_threshold:
        return SignalResult(
            signal_type="volume",
            strength=0.0,
            available=True,
            status="invalid_config",
            timestamp=eval_ts,
            metadata={
                "error": (
                    f"volume_max_ratio ({volume_max_ratio}) must be greater "
                    f"than volume_threshold ({volume_threshold})"
                )
            },
        )

    # --- Input length validation ---
    if len(candles) < price_range_period:
        return SignalResult(
            signal_type="volume",
            strength=0.0,
            available=True,
            status="insufficient_data",
            timestamp=eval_ts,
            metadata={"bars_provided": len(candles), "bars_required": price_range_period},
        )

    # --- Input data validation (positive prices, non-negative volume) ---
    for i, candle in enumerate(candles):
        o, h, l, c, v = _extract_ohlcv(candle)

        if o is None:
            return SignalResult(
                signal_type="volume",
                strength=0.0,
                available=True,
                status="invalid_data",
                timestamp=eval_ts,
                metadata={"error": f"Cannot extract OHLCV from candle at index {i}"},
            )

        if c <= 0 or h <= 0 or l <= 0:
            return SignalResult(
                signal_type="volume",
                strength=0.0,
                available=True,
                status="invalid_data",
                timestamp=eval_ts,
                metadata={
                    "error": f"Non-positive price at index {i}",
                    "index": i,
                    "close": c,
                    "high": h,
                    "low": l,
                },
            )

        if v < 0:
            return SignalResult(
                signal_type="volume",
                strength=0.0,
                available=True,
                status="invalid_data",
                timestamp=eval_ts,
                metadata={
                    "error": f"Negative volume at index {i}",
                    "index": i,
                    "volume": v,
                },
            )

    # --- Compute 100-period price range ---
    recent_candles = candles[-price_range_period:]
    high_100 = max(_extract_ohlcv(c)[1] for c in recent_candles)
    low_100 = min(_extract_ohlcv(c)[2] for c in recent_candles)

    # --- Handle flat market (zero price range) ---
    price_range = high_100 - low_100
    if price_range == 0.0:
        return SignalResult(
            signal_type="volume",
            strength=0.0,
            available=True,
            status="flat_market",
            timestamp=eval_ts,
            metadata={"high_100": high_100, "low_100": low_100},
        )

    # --- Compute price percentile for current bar ---
    current_candle = candles[-1]
    _, _, _, current_close, _ = _extract_ohlcv(current_candle)
    price_percentile = (current_close - low_100) / price_range

    # --- Compute volume MA and current volume ratio ---
    ma_candles = candles[-volume_ma_period:]
    volume_ma = sum(_extract_ohlcv(c)[4] for c in ma_candles) / volume_ma_period
    current_volume = _extract_ohlcv(current_candle)[4]

    if volume_ma == 0.0:
        # Avoid division by zero when all volumes are zero
        volume_ratio = 0.0
    else:
        volume_ratio = current_volume / volume_ma

    # --- Determine signal strength ---
    if volume_ratio >= volume_threshold and price_percentile <= price_percentile_max:
        strength = min(1.0, (volume_ratio - volume_threshold) / (volume_max_ratio - volume_threshold))
        status = "accumulation_detected"
    else:
        strength = 0.0
        status = "no_signal"

    return SignalResult(
        signal_type="volume",
        strength=strength,
        available=True,
        status=status,
        timestamp=eval_ts,
        metadata={
            "volume_ratio": volume_ratio,
            "volume_ma": volume_ma,
            "price_percentile": price_percentile,
            "high_100": high_100,
            "low_100": low_100,
            "current_close": current_close,
            "current_volume": current_volume,
        },
    )


def _extract_ohlcv(candle) -> tuple[float | None, float | None, float | None, float | None, float | None]:
    """Extract open, high, low, close, volume from a candle (dict or dataclass).

    Returns (open, high, low, close, volume) or (None, None, None, None, None)
    if extraction fails.
    """
    try:
        if isinstance(candle, dict):
            return (
                float(candle["open"]),
                float(candle["high"]),
                float(candle["low"]),
                float(candle["close"]),
                float(candle["volume"]),
            )
        else:
            return (
                float(candle.open),
                float(candle.high),
                float(candle.low),
                float(candle.close),
                float(candle.volume),
            )
    except (KeyError, AttributeError, TypeError, ValueError):
        return (None, None, None, None, None)
