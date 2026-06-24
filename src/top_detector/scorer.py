"""Confluence Scorer for the Altcoin Top Detector — pure function, no I/O.

Combines weighted signal strengths from all available analyzers into a single
confluence score (0.0–1.0). Unavailable signals are excluded from both the
numerator and denominator of the weighted average (weight redistribution).

Same algorithm as bottom_detector/scorer.py but with 5 signal types
and TOP_ weight configuration.
"""

from __future__ import annotations

from src.bottom_detector.models import SignalResult
from src.top_detector.models import ConfluenceResult, TopScorerConfig

# Mapping from signal_type string to the corresponding TopScorerConfig weight field.
_SIGNAL_WEIGHT_MAP: dict[str, str] = {
    "rsi_overbought": "weight_rsi_overbought",
    "ema_overextension": "weight_ema_overextension",
    "funding_rate": "weight_funding_rate",
    "bearish_divergence": "weight_bearish_divergence",
    "bollinger_band": "weight_bollinger_band",
}


def compute_top_confluence(
    signals: dict[str, SignalResult],
    config: TopScorerConfig,
) -> ConfluenceResult:
    """Compute the weighted confluence score from available signal results.

    Pure function — accepts a dict of signal_type→SignalResult and a
    TopScorerConfig, returns a ConfluenceResult. No I/O performed.
    Deterministic: same inputs always produce the same output.

    Args:
        signals: Mapping of signal_type string to its SignalResult.
        config: Weight configuration for each signal type.

    Returns:
        ConfluenceResult with the computed score, effective weights,
        signal details, and status.

    Raises:
        ValueError: If any weight in the config is negative.
    """
    # --- Validate weights (all must be >= 0) ---
    weights_by_signal: dict[str, float] = {}
    for signal_type, weight_attr in _SIGNAL_WEIGHT_MAP.items():
        weight = getattr(config, weight_attr)
        if weight < 0:
            raise ValueError(
                f"Weight for '{signal_type}' ({weight_attr}={weight}) must be non-negative"
            )
        weights_by_signal[signal_type] = weight

    # --- Filter to available signals only ---
    available_signals: dict[str, SignalResult] = {}
    signal_details: dict[str, object] = {}

    for signal_type, result in signals.items():
        signal_details[signal_type] = {
            "strength": result.strength,
            "available": result.available,
            "status": result.status,
        }
        if result.available:
            available_signals[signal_type] = result

    # --- Handle no available signals ---
    if not available_signals:
        return ConfluenceResult(
            score=0.0,
            status="no_data",
            signal_details=signal_details,
            effective_weights={},
        )

    # --- Compute sum of weights for available signals ---
    available_weight_sum = sum(
        weights_by_signal.get(signal_type, 0.0)
        for signal_type in available_signals
    )

    # --- Handle zero sum of available weights ---
    if available_weight_sum == 0.0:
        return ConfluenceResult(
            score=0.0,
            status="zero_weights",
            signal_details=signal_details,
            effective_weights={
                signal_type: 0.0 for signal_type in available_signals
            },
        )

    # --- Compute weighted average ---
    weighted_sum = sum(
        weights_by_signal.get(signal_type, 0.0) * result.strength
        for signal_type, result in available_signals.items()
    )
    score = weighted_sum / available_weight_sum

    # --- Compute effective weights (normalized to sum to 1.0) ---
    effective_weights: dict[str, float] = {
        signal_type: weights_by_signal.get(signal_type, 0.0) / available_weight_sum
        for signal_type in available_signals
    }

    return ConfluenceResult(
        score=score,
        status="ok",
        signal_details=signal_details,
        effective_weights=effective_weights,
    )
