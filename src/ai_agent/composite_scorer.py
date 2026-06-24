"""Composite Score Calculator for the Trading Decision Agent.

Pure calculation module that computes a weighted composite score from
normalized signals, applying confluence bonuses, regime biases, and
conflict penalties to produce a final score in [-1.0, +1.0].

Requirements covered: 2.1, 2.2, 2.3, 2.4, 2.5, 2.6
"""

from __future__ import annotations

import logging

from src.ai_agent.models import (
    AgentConfig,
    NormalizedSignal,
    ScoreResult,
    SignalBundle,
    SignalDirection,
)
from src.ai_agent.signal_aggregator import SignalAggregator

logger = logging.getLogger("ai_agent.scorer")


def _direction_value(direction: SignalDirection) -> float:
    """Convert signal direction to numeric value.

    bullish = +1.0, bearish = -1.0, neutral = 0.0
    """
    if direction == SignalDirection.BULLISH:
        return 1.0
    elif direction == SignalDirection.BEARISH:
        return -1.0
    return 0.0


class CompositeScorer:
    """Calculate composite score from signal bundle.

    The scorer implements a 5-step pipeline:
    1. Weighted sum of direction x strength for each signal
    2. Multi-timeframe confluence bonus (+20% multiplicative)
    3. Regime bias (+/-0.1 for strong trending)
    4. Conflict penalty (-30% reduction)
    5. Clamp to [-1.0, +1.0]
    """

    def __init__(self, aggregator: SignalAggregator | None = None) -> None:
        """Initialize the scorer.

        Parameters
        ----------
        aggregator : SignalAggregator | None
            Optional aggregator instance used to compute adjusted weights.
            If None, weights are computed directly from config.
        """
        self._aggregator = aggregator

    def calculate(
        self,
        bundle: SignalBundle,
        config: AgentConfig,
    ) -> ScoreResult:
        """Compute weighted composite score with adjustments.

        Steps:
        1. Weighted sum of signal directions x strengths
        2. Multi-timeframe confluence bonus (+20% if 1H and 4H agree)
        3. Regime bias (+/-0.1 for strong trending)
        4. Conflict penalty (-30% if sources disagree)
        5. Clamp to [-1.0, +1.0]

        Parameters
        ----------
        bundle : SignalBundle
            Collection of normalized signals from all available sources.
        config : AgentConfig
            Agent configuration with signal weights and parameters.

        Returns
        -------
        ScoreResult
            Full breakdown of the composite score calculation.
        """
        # Get adjusted weights (proportionally normalized for available sources)
        adjusted_weights = self._get_adjusted_weights(bundle, config)

        # Step 1: Compute weighted sum of direction x strength
        raw_weighted_sum, per_source = self._compute_weighted_sum(
            bundle, adjusted_weights
        )

        # Step 2: Apply multi-timeframe confluence bonus
        score = raw_weighted_sum
        confluence_bonus = self._compute_confluence_bonus(bundle, config)
        if confluence_bonus != 0.0:
            score *= (1.0 + confluence_bonus)

        # Step 3: Apply regime bias
        regime_bias = self._compute_regime_bias(bundle)
        score += regime_bias

        # Step 4: Apply conflict penalty (reduce absolute value by 30%)
        conflict_penalty = self._compute_conflict_penalty(bundle)
        if conflict_penalty != 0.0:
            score *= (1.0 - conflict_penalty)

        # Step 5: Clamp to [-1.0, +1.0]
        composite_score = max(-1.0, min(1.0, score))

        result = ScoreResult(
            composite_score=composite_score,
            raw_weighted_sum=raw_weighted_sum,
            confluence_bonus=confluence_bonus,
            regime_bias=regime_bias,
            conflict_penalty=conflict_penalty,
            per_source_contribution=per_source,
        )

        logger.info(
            "Composite score: %.4f (raw=%.4f, confluence=%.2f, "
            "regime_bias=%.2f, conflict=%.2f)",
            composite_score,
            raw_weighted_sum,
            confluence_bonus,
            regime_bias,
            conflict_penalty,
        )

        return result

    def _get_adjusted_weights(
        self,
        bundle: SignalBundle,
        config: AgentConfig,
    ) -> dict[str, float]:
        """Get proportionally adjusted weights for available signals.

        If an aggregator is available, delegates to it. Otherwise computes
        directly from config weights.
        """
        if self._aggregator is not None:
            return self._aggregator.get_adjusted_weights(bundle)

        # Compute directly from config
        base_weights = config.signal_weights
        active_weights: dict[str, float] = {}
        for source_id in bundle.signals:
            if source_id in base_weights:
                active_weights[source_id] = base_weights[source_id]

        if not active_weights:
            return {}

        total = sum(active_weights.values())
        if total <= 0:
            n = len(active_weights)
            return {sid: 1.0 / n for sid in active_weights}

        return {sid: w / total for sid, w in active_weights.items()}

    def _compute_weighted_sum(
        self,
        bundle: SignalBundle,
        adjusted_weights: dict[str, float],
    ) -> tuple[float, dict[str, float]]:
        """Compute weighted sum of direction_value x strength x weight.

        Returns
        -------
        tuple[float, dict[str, float]]
            The raw weighted sum and per-source contribution breakdown.
        """
        weighted_sum = 0.0
        per_source: dict[str, float] = {}

        for source_id, signal in bundle.signals.items():
            weight = adjusted_weights.get(source_id, 0.0)
            direction_val = _direction_value(signal.direction)
            contribution = direction_val * signal.strength * weight
            per_source[source_id] = contribution
            weighted_sum += contribution

        return weighted_sum, per_source

    def _compute_confluence_bonus(
        self,
        bundle: SignalBundle,
        config: AgentConfig,
    ) -> float:
        """Check for multi-timeframe confluence between 1H and 4H signals.

        Returns the confluence bonus percentage (e.g. 0.20 for 20%) if
        both 1H and 4H signals agree in direction (both bullish or both
        bearish). Returns 0.0 otherwise.
        """
        signals_1h: list[NormalizedSignal] = []
        signals_4h: list[NormalizedSignal] = []

        for signal in bundle.signals.values():
            tf = signal.timeframe.lower()
            if tf == "1h":
                signals_1h.append(signal)
            elif tf == "4h":
                signals_4h.append(signal)

        if not signals_1h or not signals_4h:
            return 0.0

        # Determine dominant direction for each timeframe
        # Use the strongest signal in each timeframe
        best_1h = max(signals_1h, key=lambda s: s.strength)
        best_4h = max(signals_4h, key=lambda s: s.strength)

        # Both must be non-neutral and agree in direction
        if (
            best_1h.direction != SignalDirection.NEUTRAL
            and best_4h.direction != SignalDirection.NEUTRAL
            and best_1h.direction == best_4h.direction
        ):
            return config.confluence_bonus_pct  # default 0.20

        return 0.0

    def _compute_regime_bias(self, bundle: SignalBundle) -> float:
        """Compute regime bias based on regime_detector signal.

        +0.1 if regime_detector shows TRENDING_UP (bullish) with strength > 0.7
        -0.1 if regime_detector shows TRENDING_DOWN (bearish) with strength > 0.7
        0.0 otherwise
        """
        regime_signal = bundle.signals.get("regime_detector")
        if regime_signal is None:
            return 0.0

        if regime_signal.strength > 0.7:
            if regime_signal.direction == SignalDirection.BULLISH:
                return 0.1
            elif regime_signal.direction == SignalDirection.BEARISH:
                return -0.1

        return 0.0

    def _compute_conflict_penalty(self, bundle: SignalBundle) -> float:
        """Compute conflict penalty when sources disagree.

        If more than 50% of active sources with strength > 0.5 disagree
        in direction (some bullish, some bearish), apply a 30% reduction.

        The interpretation: among all directional (non-neutral) sources
        with strength > 0.5, determine the majority direction. If the
        minority direction accounts for more than 50% of those sources
        (effectively an even split), apply the penalty.

        Returns
        -------
        float
            0.30 if conflict detected, 0.0 otherwise.
        """
        # Only consider signals with strength > 0.5 and non-neutral direction
        strong_signals = [
            s for s in bundle.signals.values()
            if s.strength > 0.5 and s.direction != SignalDirection.NEUTRAL
        ]

        if len(strong_signals) < 2:
            return 0.0

        bullish_count = sum(
            1 for s in strong_signals if s.direction == SignalDirection.BULLISH
        )
        bearish_count = sum(
            1 for s in strong_signals if s.direction == SignalDirection.BEARISH
        )

        # Both directions must be present for conflict
        if bullish_count == 0 or bearish_count == 0:
            return 0.0

        total_strong = len(strong_signals)

        # Conflict: more than 50% of strong sources disagree with the majority.
        # Determine majority direction, then check if minority > 50% of total.
        # Since minority can be at most 50% (by definition), we use >= 0.5
        # to capture even splits (e.g., 2 bullish, 2 bearish → 2/4 = 0.5).
        # The requirement "more than half disagree" is interpreted as the
        # minority faction being at least half of the strong sources.
        minority = min(bullish_count, bearish_count)
        if minority / total_strong >= 0.5:
            return 0.30

        return 0.0
