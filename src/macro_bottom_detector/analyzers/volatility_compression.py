"""Volatility compression signal analyzer.

Detects periods of historically low volatility by computing the percentile rank
of the current 30-day rolling standard deviation of daily log returns relative
to the full history. Low volatility often precedes large directional moves.
"""

from __future__ import annotations

import numpy as np

from src.macro_bottom_detector.models import MacroSignalResult

_SIGNAL_TYPE = "volatility_compression"


def analyze_volatility_compression(
    daily_candles: list[dict],
    *,
    rolling_window: int = 30,
    percentile_threshold: float = 0.20,
) -> MacroSignalResult:
    """Compute the volatility compression signal strength.

    Parameters
    ----------
    daily_candles : list[dict]
        Daily candles with at least a 'close' key each.
    rolling_window : int
        Window size for rolling standard deviation of log returns.
        Default 30 (30-day rolling volatility).
    percentile_threshold : float
        Percentile below which the signal activates.
        Default 0.20 means the 20th percentile of historical volatility.

    Returns
    -------
    MacroSignalResult
        available=False if fewer than 2 * rolling_window candles.
        strength=0.0 if current volatility percentile >= threshold.
        strength=min(1.0, (threshold - percentile) / threshold) otherwise.
    """
    min_candles = 2 * rolling_window

    if len(daily_candles) < min_candles:
        return MacroSignalResult(
            signal_type=_SIGNAL_TYPE,
            strength=0.0,
            available=False,
            metadata={"reason": "insufficient_data", "candles": len(daily_candles)},
        )

    closes = np.array([candle["close"] for candle in daily_candles], dtype=np.float64)

    # Compute daily log returns: ln(close[i] / close[i-1])
    log_returns = np.log(closes[1:] / closes[:-1])

    # Compute rolling standard deviation of log returns
    # We need at least rolling_window log returns for each rolling std value
    n_returns = len(log_returns)
    rolling_stds = np.array([
        np.std(log_returns[i : i + rolling_window], ddof=0)
        for i in range(n_returns - rolling_window + 1)
    ])

    # Current volatility is the last rolling std value
    current_vol = rolling_stds[-1]

    # Compute percentile rank of current volatility within the full series
    # Percentile rank = fraction of values that are <= current value
    percentile = float(np.sum(rolling_stds <= current_vol)) / len(rolling_stds)

    # Compute signal strength
    if percentile >= percentile_threshold:
        strength = 0.0
    else:
        strength = min(1.0, (percentile_threshold - percentile) / percentile_threshold)

    return MacroSignalResult(
        signal_type=_SIGNAL_TYPE,
        strength=strength,
        available=True,
        metadata={
            "current_volatility": float(current_vol),
            "percentile": percentile,
            "rolling_window": rolling_window,
            "num_rolling_values": len(rolling_stds),
        },
    )
