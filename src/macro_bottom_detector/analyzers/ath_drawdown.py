"""ATH drawdown signal analyzer.

Computes how far the current price has drawn down from the all-time high.
A larger drawdown from ATH indicates stronger macro discount conditions.
"""

from __future__ import annotations

from src.macro_bottom_detector.models import MacroSignalResult

_SIGNAL_TYPE = "ath_drawdown"


def analyze_ath_drawdown(
    daily_candles: list[dict],
    *,
    drawdown_min: float = 0.50,
    drawdown_max: float = 0.85,
) -> MacroSignalResult:
    """Compute the ATH drawdown signal strength.

    Parameters
    ----------
    daily_candles : list[dict]
        Daily candles with 'high' and 'close' keys each.
    drawdown_min : float
        Minimum drawdown fraction to activate the signal (default 0.50 = 50%).
        Drawdowns at or below this level yield strength 0.0.
    drawdown_max : float
        Drawdown fraction at which signal reaches full strength (default 0.85 = 85%).

    Returns
    -------
    MacroSignalResult
        available=False if no candles are provided.
        strength=0.0 if drawdown <= drawdown_min.
        strength=min(1.0, (drawdown - drawdown_min) / (drawdown_max - drawdown_min))
        otherwise.

    Notes
    -----
    Uses max(highs) from available candles as ATH proxy — no minimum candle
    requirement (per Requirement 9.5).
    """
    if not daily_candles:
        return MacroSignalResult(
            signal_type=_SIGNAL_TYPE,
            strength=0.0,
            available=False,
            metadata={"reason": "insufficient_data", "candles": 0},
        )

    ath = max(candle["high"] for candle in daily_candles)
    current_close = daily_candles[-1]["close"]

    # Handle edge case where ATH equals zero (shouldn't happen with real data)
    if ath == 0:
        return MacroSignalResult(
            signal_type=_SIGNAL_TYPE,
            strength=0.0,
            available=True,
            metadata={"ath": ath, "close": current_close, "drawdown": 0.0},
        )

    drawdown = (ath - current_close) / ath

    if drawdown <= drawdown_min:
        strength = 0.0
    else:
        strength = min(1.0, (drawdown - drawdown_min) / (drawdown_max - drawdown_min))

    return MacroSignalResult(
        signal_type=_SIGNAL_TYPE,
        strength=strength,
        available=True,
        metadata={
            "ath": ath,
            "close": current_close,
            "drawdown": drawdown,
        },
    )
