"""Confluence Scorer — pure function, no I/O.

Combines weighted signal strengths from all available analyzers into a single
confluence score (0.0–1.0). Unavailable signals are excluded from both the
numerator and denominator of the weighted average.
"""

from __future__ import annotations

import time

from src.bottom_detector.models import ConfluenceResult, ScorerConfig, SignalResult

# Mapping from signal_type string to the corresponding ScorerConfig weight field.
_SIGNAL_WEIGHT_MAP: dict[str, str] = {
    "volume": "weight_volume",
    "mtf_rsi": "weight_mtf_rsi",
    "funding_rate": "weight_funding_rate",
    "exchange_flow": "weight_exchange_flow",
}


def compute_confluence(
    signals: dict[str, SignalResult],
    config: ScorerConfig,
) -> ConfluenceResult:
    """Compute the weighted confluence score from available signal results.

    Pure function — accepts a dict of signal_type→SignalResult and a
    ScorerConfig, returns a ConfluenceResult. No I/O performed.

    Args:
        signals: Mapping of signal_type string to its SignalResult.
        config: Weight configuration for each signal type.

    Returns:
        ConfluenceResult with the computed score, effective weights,
        excluded signals, and metadata.

    Raises:
        ValueError: If any weight in the config is negative.
    """
    eval_ts = int(time.time())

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
    excluded_signals: list[str] = []
    signal_strengths: dict[str, float] = {}
    signal_available: dict[str, bool] = {}

    for signal_type, result in signals.items():
        signal_strengths[signal_type] = result.strength
        signal_available[signal_type] = result.available
        if result.available:
            available_signals[signal_type] = result
        else:
            excluded_signals.append(signal_type)

    # --- Handle no available signals ---
    if not available_signals:
        return ConfluenceResult(
            score=0.0,
            status="no_data",
            signal_strengths=signal_strengths,
            signal_available=signal_available,
            effective_weights={},
            excluded_signals=excluded_signals,
            timestamp=eval_ts,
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
            signal_strengths=signal_strengths,
            signal_available=signal_available,
            effective_weights={
                signal_type: 0.0 for signal_type in available_signals
            },
            excluded_signals=excluded_signals,
            timestamp=eval_ts,
        )

    # --- Compute weighted average ---
    weighted_sum = sum(
        weights_by_signal.get(signal_type, 0.0) * result.strength
        for signal_type, result in available_signals.items()
    )
    score = weighted_sum / available_weight_sum

    # --- Compute effective weights (normalized) ---
    effective_weights: dict[str, float] = {
        signal_type: weights_by_signal.get(signal_type, 0.0) / available_weight_sum
        for signal_type in available_signals
    }

    return ConfluenceResult(
        score=score,
        status="ok",
        signal_strengths=signal_strengths,
        signal_available=signal_available,
        effective_weights=effective_weights,
        excluded_signals=excluded_signals,
        timestamp=eval_ts,
    )
