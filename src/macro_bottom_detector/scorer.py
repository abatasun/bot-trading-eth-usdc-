"""Macro confluence scorer.

Computes a weighted average of available macro signal strengths,
normalizing weights across only the signals that are available.
"""

from __future__ import annotations

from src.macro_bottom_detector.models import MacroConfluenceResult, MacroSignalResult


def compute_macro_confluence(
    signals: dict[str, MacroSignalResult],
    weights: dict[str, float],
) -> MacroConfluenceResult:
    """Compute weighted average of available macro signals.

    Parameters
    ----------
    signals : dict[str, MacroSignalResult]
        Signal results keyed by signal type name.
    weights : dict[str, float]
        Weights keyed by signal type name (must be non-negative).

    Returns
    -------
    MacroConfluenceResult
        Weighted average score normalized across available signals only.
        Returns score=0.0 with status="no_data" if no signals are available
        or if the sum of weights for available signals is zero.
    """
    # Build signal_strengths and signal_available maps from all signals
    signal_strengths: dict[str, float] = {
        name: sig.strength for name, sig in signals.items()
    }
    signal_available: dict[str, bool] = {
        name: sig.available for name, sig in signals.items()
    }

    # Filter to available signals only
    available_signals = {
        name: sig for name, sig in signals.items() if sig.available
    }

    # No available signals → no_data
    if not available_signals:
        return MacroConfluenceResult(
            score=0.0,
            status="no_data",
            signal_strengths=signal_strengths,
            signal_available=signal_available,
            effective_weights={},
        )

    # Compute sum of weights for available signals
    weight_sum = sum(weights.get(name, 0.0) for name in available_signals)

    # If all available signals have zero weight → no_data
    if weight_sum == 0.0:
        return MacroConfluenceResult(
            score=0.0,
            status="no_data",
            signal_strengths=signal_strengths,
            signal_available=signal_available,
            effective_weights={},
        )

    # Compute effective weights (normalized to sum to 1.0)
    effective_weights: dict[str, float] = {
        name: weights.get(name, 0.0) / weight_sum for name in available_signals
    }

    # Compute weighted average
    score = sum(
        sig.strength * effective_weights[name]
        for name, sig in available_signals.items()
    )

    # Clamp to [0.0, 1.0]
    score = max(0.0, min(1.0, score))

    return MacroConfluenceResult(
        score=score,
        status="ok",
        signal_strengths=signal_strengths,
        signal_available=signal_available,
        effective_weights=effective_weights,
    )
