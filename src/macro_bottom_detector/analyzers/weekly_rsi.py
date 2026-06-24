"""Weekly RSI extreme signal analyzer.

Computes the 14-period RSI from weekly candle close prices using Wilder
smoothing (alpha = 1/period). Signals activate when RSI drops below the
threshold, with strength scaling linearly toward 1.0 at the extreme level.
"""

from __future__ import annotations

from src.macro_bottom_detector.models import MacroSignalResult


def analyze_weekly_rsi(
    weekly_candles: list[dict],
    *,
    rsi_period: int = 14,
    threshold: float = 30.0,
    extreme: float = 15.0,
) -> MacroSignalResult:
    """Compute weekly RSI extreme signal.

    Parameters
    ----------
    weekly_candles : list[dict]
        Weekly candles with at least a 'close' field.
    rsi_period : int
        RSI lookback period (default 14).
    threshold : float
        RSI level below which the signal activates (default 30).
    extreme : float
        RSI level at which the signal reaches full strength (default 15).

    Returns
    -------
    MacroSignalResult
        signal_type="weekly_rsi", strength in [0.0, 1.0].
        available=False if fewer than rsi_period + 2 weekly candles.
    """
    min_candles = rsi_period + 2
    if len(weekly_candles) < min_candles:
        return MacroSignalResult(
            signal_type="weekly_rsi",
            strength=0.0,
            available=False,
            metadata={"reason": "insufficient_data", "required": min_candles, "got": len(weekly_candles)},
        )

    # Extract close prices
    closes = [candle["close"] for candle in weekly_candles]

    # Compute RSI using Wilder smoothing
    rsi = _compute_rsi_wilder(closes, rsi_period)

    # Compute signal strength
    if rsi >= threshold:
        strength = 0.0
    else:
        strength = min(1.0, (threshold - rsi) / (threshold - extreme))

    return MacroSignalResult(
        signal_type="weekly_rsi",
        strength=strength,
        available=True,
        metadata={"rsi": rsi, "threshold": threshold, "extreme": extreme},
    )


def _compute_rsi_wilder(closes: list[float], period: int) -> float:
    """Compute RSI using Wilder smoothing (exponential moving average with alpha=1/period).

    Parameters
    ----------
    closes : list[float]
        Sequence of close prices (must have at least period + 1 elements).
    period : int
        RSI lookback period.

    Returns
    -------
    float
        RSI value for the most recent close.
    """
    # Compute price changes
    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]

    # Separate gains and losses
    gains = [max(0.0, d) for d in deltas]
    losses = [max(0.0, -d) for d in deltas]

    # Initial average gain/loss: simple average of first `period` values
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    # Wilder smoothing for remaining values (alpha = 1/period)
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period

    # Compute RSI
    if avg_loss == 0.0:
        return 100.0
    rs = avg_gain / avg_loss
    rsi = 100.0 - (100.0 / (1.0 + rs))
    return rsi
