"""MA200 distance signal analyzer.

Computes how far the current price is below the 200-day simple moving average.
A larger distance below MA200 indicates stronger macro oversold conditions.
"""

from __future__ import annotations

from src.macro_bottom_detector.models import MacroSignalResult

_SIGNAL_TYPE = "ma200_distance"
_REQUIRED_CANDLES = 200


def analyze_ma200_distance(
    daily_candles: list[dict],
    *,
    max_distance: float = 0.40,
) -> MacroSignalResult:
    """Compute the MA200 distance signal strength.

    Parameters
    ----------
    daily_candles : list[dict]
        Daily candles with at least a 'close' key each.
    max_distance : float
        Maximum distance (as a fraction) for full signal strength.
        Default 0.40 means 40% below MA200 yields strength 1.0.

    Returns
    -------
    MacroSignalResult
        available=False if fewer than 200 candles.
        strength=0.0 if close >= MA200.
        strength=min(1.0, abs(distance) / max_distance) if close < MA200.
    """
    if len(daily_candles) < _REQUIRED_CANDLES:
        return MacroSignalResult(
            signal_type=_SIGNAL_TYPE,
            strength=0.0,
            available=False,
            metadata={"reason": "insufficient_data", "candles": len(daily_candles)},
        )

    closes = [candle["close"] for candle in daily_candles[-_REQUIRED_CANDLES:]]
    ma200 = sum(closes) / _REQUIRED_CANDLES
    current_close = closes[-1]

    distance = (current_close - ma200) / ma200

    if distance >= 0:
        strength = 0.0
    else:
        strength = min(1.0, abs(distance) / max_distance)

    return MacroSignalResult(
        signal_type=_SIGNAL_TYPE,
        strength=strength,
        available=True,
        metadata={
            "ma200": ma200,
            "close": current_close,
            "distance": distance,
        },
    )
