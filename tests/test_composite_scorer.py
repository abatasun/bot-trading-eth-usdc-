"""Unit tests for CompositeScorer.

Tests cover:
- Basic weighted sum calculation
- Multi-timeframe confluence bonus
- Regime bias application
- Conflict penalty detection
- Score clamping to [-1.0, +1.0]
- Full pipeline integration
"""

from __future__ import annotations

import time

import pytest

from src.ai_agent.composite_scorer import CompositeScorer, _direction_value
from src.ai_agent.models import (
    AgentConfig,
    NormalizedSignal,
    ScoreResult,
    SignalBundle,
    SignalDirection,
)


# ─── Helpers ──────────────────────────────────────────────────────────────────


def _make_signal(
    source: str,
    direction: SignalDirection = SignalDirection.BULLISH,
    strength: float = 0.8,
    timeframe: str = "1h",
    ts: int | None = None,
) -> NormalizedSignal:
    return NormalizedSignal(
        source=source,
        direction=direction,
        strength=strength,
        timeframe=timeframe,
        timestamp=ts or int(time.time()),
    )


def _make_bundle(signals: list[NormalizedSignal]) -> SignalBundle:
    return SignalBundle(
        signals={s.source: s for s in signals},
        collected_at=int(time.time()),
    )


def _make_config(weights: dict[str, float] | None = None, **kwargs) -> AgentConfig:
    if weights is None:
        weights = {
            "regime_detector": 0.20,
            "bottom_detector_multi": 0.20,
            "bottom_detector_macro": 0.10,
            "rsi_divergence": 0.20,
            "ml_classifier": 0.15,
            "price_action": 0.15,
        }
    return AgentConfig(signal_weights=weights, **kwargs)


# ─── Tests: direction_value helper ────────────────────────────────────────────


def test_direction_value_bullish():
    assert _direction_value(SignalDirection.BULLISH) == 1.0


def test_direction_value_bearish():
    assert _direction_value(SignalDirection.BEARISH) == -1.0


def test_direction_value_neutral():
    assert _direction_value(SignalDirection.NEUTRAL) == 0.0


# ─── Tests: Basic weighted sum ────────────────────────────────────────────────


def test_single_bullish_signal():
    """Single bullish signal with full strength produces positive score."""
    scorer = CompositeScorer()
    bundle = _make_bundle([
        _make_signal("regime_detector", SignalDirection.BULLISH, 1.0, "1h"),
    ])
    config = _make_config({"regime_detector": 1.0})

    result = scorer.calculate(bundle, config)

    # direction(+1) * strength(1.0) * weight(1.0) = 1.0
    assert result.raw_weighted_sum == pytest.approx(1.0)
    assert result.composite_score == pytest.approx(1.0)


def test_single_bearish_signal():
    """Single bearish signal with full strength produces negative score."""
    scorer = CompositeScorer()
    bundle = _make_bundle([
        _make_signal("regime_detector", SignalDirection.BEARISH, 1.0, "1h"),
    ])
    config = _make_config({"regime_detector": 1.0})

    result = scorer.calculate(bundle, config)

    assert result.raw_weighted_sum == pytest.approx(-1.0)


def test_neutral_signal_contributes_zero():
    """Neutral signal contributes 0 to weighted sum."""
    scorer = CompositeScorer()
    bundle = _make_bundle([
        _make_signal("regime_detector", SignalDirection.NEUTRAL, 1.0, "1h"),
    ])
    config = _make_config({"regime_detector": 1.0})

    result = scorer.calculate(bundle, config)

    assert result.raw_weighted_sum == pytest.approx(0.0)
    assert result.composite_score == pytest.approx(0.0)


def test_multiple_signals_weighted_sum():
    """Multiple signals produce correct weighted sum."""
    scorer = CompositeScorer()
    bundle = _make_bundle([
        _make_signal("a", SignalDirection.BULLISH, 0.8, "1h"),
        _make_signal("b", SignalDirection.BEARISH, 0.6, "4h"),
    ])
    config = _make_config({"a": 0.6, "b": 0.4})

    result = scorer.calculate(bundle, config)

    # a: +1 * 0.8 * 0.6 = +0.48
    # b: -1 * 0.6 * 0.4 = -0.24
    # sum = 0.24
    expected_raw = 0.48 - 0.24
    assert result.raw_weighted_sum == pytest.approx(expected_raw, abs=0.001)


def test_per_source_contribution_breakdown():
    """Per-source contributions are correctly recorded."""
    scorer = CompositeScorer()
    bundle = _make_bundle([
        _make_signal("a", SignalDirection.BULLISH, 0.5, "1h"),
        _make_signal("b", SignalDirection.BEARISH, 0.3, "4h"),
    ])
    config = _make_config({"a": 0.7, "b": 0.3})

    result = scorer.calculate(bundle, config)

    assert "a" in result.per_source_contribution
    assert "b" in result.per_source_contribution
    assert result.per_source_contribution["a"] == pytest.approx(1.0 * 0.5 * 0.7, abs=0.001)
    assert result.per_source_contribution["b"] == pytest.approx(-1.0 * 0.3 * 0.3, abs=0.001)


# ─── Tests: Confluence bonus ─────────────────────────────────────────────────


def test_confluence_bonus_both_bullish():
    """1H and 4H both bullish triggers +20% confluence bonus."""
    scorer = CompositeScorer()
    bundle = _make_bundle([
        _make_signal("a", SignalDirection.BULLISH, 0.8, "1h"),
        _make_signal("b", SignalDirection.BULLISH, 0.7, "4h"),
    ])
    config = _make_config({"a": 0.5, "b": 0.5})

    result = scorer.calculate(bundle, config)

    assert result.confluence_bonus == pytest.approx(0.20)
    # raw = 0.5*0.8 + 0.5*0.7 = 0.75
    # after confluence: 0.75 * 1.2 = 0.9
    expected_raw = 0.5 * 0.8 + 0.5 * 0.7
    assert result.raw_weighted_sum == pytest.approx(expected_raw, abs=0.001)


def test_confluence_bonus_both_bearish():
    """1H and 4H both bearish triggers confluence bonus."""
    scorer = CompositeScorer()
    bundle = _make_bundle([
        _make_signal("a", SignalDirection.BEARISH, 0.9, "1h"),
        _make_signal("b", SignalDirection.BEARISH, 0.8, "4h"),
    ])
    config = _make_config({"a": 0.5, "b": 0.5})

    result = scorer.calculate(bundle, config)

    assert result.confluence_bonus == pytest.approx(0.20)


def test_no_confluence_when_directions_disagree():
    """1H bullish and 4H bearish — no confluence bonus."""
    scorer = CompositeScorer()
    bundle = _make_bundle([
        _make_signal("a", SignalDirection.BULLISH, 0.8, "1h"),
        _make_signal("b", SignalDirection.BEARISH, 0.7, "4h"),
    ])
    config = _make_config({"a": 0.5, "b": 0.5})

    result = scorer.calculate(bundle, config)

    assert result.confluence_bonus == pytest.approx(0.0)


def test_no_confluence_when_one_neutral():
    """1H bullish and 4H neutral — no confluence bonus."""
    scorer = CompositeScorer()
    bundle = _make_bundle([
        _make_signal("a", SignalDirection.BULLISH, 0.8, "1h"),
        _make_signal("b", SignalDirection.NEUTRAL, 0.7, "4h"),
    ])
    config = _make_config({"a": 0.5, "b": 0.5})

    result = scorer.calculate(bundle, config)

    assert result.confluence_bonus == pytest.approx(0.0)


def test_no_confluence_when_no_4h_signal():
    """Only 1H signals present — no confluence bonus."""
    scorer = CompositeScorer()
    bundle = _make_bundle([
        _make_signal("a", SignalDirection.BULLISH, 0.8, "1h"),
        _make_signal("b", SignalDirection.BULLISH, 0.7, "1h"),
    ])
    config = _make_config({"a": 0.5, "b": 0.5})

    result = scorer.calculate(bundle, config)

    assert result.confluence_bonus == pytest.approx(0.0)


# ─── Tests: Regime bias ──────────────────────────────────────────────────────


def test_regime_bias_trending_up_strong():
    """Regime detector bullish with strength > 0.7 adds +0.1 bias."""
    scorer = CompositeScorer()
    bundle = _make_bundle([
        _make_signal("regime_detector", SignalDirection.BULLISH, 0.85, "4h"),
    ])
    config = _make_config({"regime_detector": 1.0})

    result = scorer.calculate(bundle, config)

    assert result.regime_bias == pytest.approx(0.1)


def test_regime_bias_trending_down_strong():
    """Regime detector bearish with strength > 0.7 adds -0.1 bias."""
    scorer = CompositeScorer()
    bundle = _make_bundle([
        _make_signal("regime_detector", SignalDirection.BEARISH, 0.9, "4h"),
    ])
    config = _make_config({"regime_detector": 1.0})

    result = scorer.calculate(bundle, config)

    assert result.regime_bias == pytest.approx(-0.1)


def test_regime_bias_not_applied_when_weak():
    """Regime detector with strength <= 0.7 does not apply bias."""
    scorer = CompositeScorer()
    bundle = _make_bundle([
        _make_signal("regime_detector", SignalDirection.BULLISH, 0.7, "4h"),
    ])
    config = _make_config({"regime_detector": 1.0})

    result = scorer.calculate(bundle, config)

    assert result.regime_bias == pytest.approx(0.0)


def test_regime_bias_not_applied_when_neutral():
    """Regime detector neutral does not apply bias."""
    scorer = CompositeScorer()
    bundle = _make_bundle([
        _make_signal("regime_detector", SignalDirection.NEUTRAL, 0.9, "4h"),
    ])
    config = _make_config({"regime_detector": 1.0})

    result = scorer.calculate(bundle, config)

    assert result.regime_bias == pytest.approx(0.0)


def test_regime_bias_not_applied_when_no_regime_signal():
    """No regime_detector signal — no bias applied."""
    scorer = CompositeScorer()
    bundle = _make_bundle([
        _make_signal("price_action", SignalDirection.BULLISH, 0.9, "1h"),
    ])
    config = _make_config({"price_action": 1.0})

    result = scorer.calculate(bundle, config)

    assert result.regime_bias == pytest.approx(0.0)


# ─── Tests: Conflict penalty ─────────────────────────────────────────────────


def test_conflict_penalty_even_split():
    """Even split of strong signals triggers 30% conflict penalty."""
    scorer = CompositeScorer()
    bundle = _make_bundle([
        _make_signal("a", SignalDirection.BULLISH, 0.8, "1h"),
        _make_signal("b", SignalDirection.BULLISH, 0.7, "1h"),
        _make_signal("c", SignalDirection.BEARISH, 0.9, "1h"),
        _make_signal("d", SignalDirection.BEARISH, 0.6, "1h"),
    ])
    config = _make_config({"a": 0.25, "b": 0.25, "c": 0.25, "d": 0.25})

    result = scorer.calculate(bundle, config)

    # 2 bullish, 2 bearish with strength > 0.5 → minority/total = 2/4 = 0.5
    # 0.5 >= 0.5 → conflict penalty applies
    assert result.conflict_penalty == pytest.approx(0.30)


def test_no_conflict_when_all_agree():
    """All signals agree in direction — no conflict penalty."""
    scorer = CompositeScorer()
    bundle = _make_bundle([
        _make_signal("a", SignalDirection.BULLISH, 0.8, "1h"),
        _make_signal("b", SignalDirection.BULLISH, 0.9, "1h"),
        _make_signal("c", SignalDirection.BULLISH, 0.7, "1h"),
    ])
    config = _make_config({"a": 0.4, "b": 0.3, "c": 0.3})

    result = scorer.calculate(bundle, config)

    assert result.conflict_penalty == pytest.approx(0.0)


def test_no_conflict_when_weak_signals():
    """Disagreeing signals with strength <= 0.5 don't trigger penalty."""
    scorer = CompositeScorer()
    bundle = _make_bundle([
        _make_signal("a", SignalDirection.BULLISH, 0.8, "1h"),
        _make_signal("b", SignalDirection.BEARISH, 0.3, "1h"),  # weak
    ])
    config = _make_config({"a": 0.5, "b": 0.5})

    result = scorer.calculate(bundle, config)

    assert result.conflict_penalty == pytest.approx(0.0)


def test_no_conflict_single_signal():
    """Single signal cannot have conflict."""
    scorer = CompositeScorer()
    bundle = _make_bundle([
        _make_signal("a", SignalDirection.BULLISH, 0.9, "1h"),
    ])
    config = _make_config({"a": 1.0})

    result = scorer.calculate(bundle, config)

    assert result.conflict_penalty == pytest.approx(0.0)


# ─── Tests: Score clamping ────────────────────────────────────────────────────


def test_score_clamped_at_positive_one():
    """Score is clamped to +1.0 maximum."""
    scorer = CompositeScorer()
    # Strong bullish with confluence and regime bias to push above 1.0
    bundle = _make_bundle([
        _make_signal("regime_detector", SignalDirection.BULLISH, 1.0, "1h"),
        _make_signal("price_action", SignalDirection.BULLISH, 1.0, "4h"),
    ])
    config = _make_config({"regime_detector": 0.5, "price_action": 0.5})

    result = scorer.calculate(bundle, config)

    # raw = 1.0, confluence = 1.0 * 1.2 = 1.2, + regime bias 0.1 = 1.3
    # clamped to 1.0
    assert result.composite_score == pytest.approx(1.0)
    assert result.composite_score <= 1.0


def test_score_clamped_at_negative_one():
    """Score is clamped to -1.0 minimum."""
    scorer = CompositeScorer()
    bundle = _make_bundle([
        _make_signal("regime_detector", SignalDirection.BEARISH, 1.0, "1h"),
        _make_signal("price_action", SignalDirection.BEARISH, 1.0, "4h"),
    ])
    config = _make_config({"regime_detector": 0.5, "price_action": 0.5})

    result = scorer.calculate(bundle, config)

    # raw = -1.0, confluence = -1.0 * 1.2 = -1.2, + regime bias -0.1 = -1.3
    # clamped to -1.0
    assert result.composite_score == pytest.approx(-1.0)
    assert result.composite_score >= -1.0


# ─── Tests: Full pipeline integration ────────────────────────────────────────


def test_full_pipeline_bullish_with_confluence():
    """Full pipeline: bullish signals with confluence bonus."""
    scorer = CompositeScorer()
    bundle = _make_bundle([
        _make_signal("regime_detector", SignalDirection.BULLISH, 0.6, "4h"),
        _make_signal("rsi_divergence", SignalDirection.BULLISH, 0.7, "1h"),
        _make_signal("price_action", SignalDirection.NEUTRAL, 0.5, "1h"),
    ])
    config = _make_config({
        "regime_detector": 0.40,
        "rsi_divergence": 0.40,
        "price_action": 0.20,
    })

    result = scorer.calculate(bundle, config)

    # Weights already sum to 1.0 (all sources present)
    # raw = (+1*0.6*0.4) + (+1*0.7*0.4) + (0*0.5*0.2) = 0.24 + 0.28 + 0 = 0.52
    # Confluence: 4h bullish (regime_detector) + 1h bullish (rsi_divergence) → +20%
    # score = 0.52 * 1.2 = 0.624
    # Regime bias: regime_detector bullish but strength 0.6 <= 0.7 → no bias
    # Conflict: no bearish strong signals → no penalty
    assert result.raw_weighted_sum == pytest.approx(0.52, abs=0.001)
    assert result.confluence_bonus == pytest.approx(0.20)
    assert result.regime_bias == pytest.approx(0.0)
    assert result.conflict_penalty == pytest.approx(0.0)
    assert result.composite_score == pytest.approx(0.624, abs=0.001)


def test_full_pipeline_mixed_signals_no_conflict():
    """Mixed signals where minority is weak — no conflict penalty."""
    scorer = CompositeScorer()
    bundle = _make_bundle([
        _make_signal("a", SignalDirection.BULLISH, 0.9, "1h"),
        _make_signal("b", SignalDirection.BULLISH, 0.8, "1h"),
        _make_signal("c", SignalDirection.BEARISH, 0.6, "1h"),
    ])
    config = _make_config({"a": 0.4, "b": 0.3, "c": 0.3})

    result = scorer.calculate(bundle, config)

    # 2 bullish strong, 1 bearish strong → minority = 1/3 = 0.33 < 0.5
    assert result.conflict_penalty == pytest.approx(0.0)


def test_empty_bundle_produces_zero():
    """Empty signal bundle produces zero score."""
    scorer = CompositeScorer()
    bundle = SignalBundle(signals={}, collected_at=int(time.time()))
    config = _make_config()

    result = scorer.calculate(bundle, config)

    assert result.composite_score == pytest.approx(0.0)
    assert result.raw_weighted_sum == pytest.approx(0.0)


def test_weight_proportional_adjustment():
    """Weights are proportionally adjusted when not all sources present."""
    scorer = CompositeScorer()
    # Only 2 of 6 sources present
    bundle = _make_bundle([
        _make_signal("regime_detector", SignalDirection.BULLISH, 1.0, "1h"),
        _make_signal("price_action", SignalDirection.BULLISH, 1.0, "1h"),
    ])
    config = _make_config()  # default weights

    result = scorer.calculate(bundle, config)

    # regime_detector: 0.20, price_action: 0.15
    # adjusted: regime = 0.20/0.35 ≈ 0.571, price = 0.15/0.35 ≈ 0.429
    # raw = 1.0*0.571 + 1.0*0.429 = 1.0
    assert result.raw_weighted_sum == pytest.approx(1.0, abs=0.01)
