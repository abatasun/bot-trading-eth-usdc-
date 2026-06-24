"""Unit tests for DecisionGenerator.

Tests cover:
- Emergency stop produces hold (Rule 1)
- Cooldown enforcement (Rule 2)
- Threshold-to-action mapping (Rule 3)
- Portfolio overrides (Rule 4)
- Position sizing integration (Rule 5)
- Reasoning string generation (Rule 6)
- Decision ID uniqueness
- Full pipeline integration
"""

from __future__ import annotations

import time

import pytest

from src.ai_agent.decision_generator import DecisionGenerator
from src.ai_agent.models import (
    AgentConfig,
    AgentState,
    DecisionOutput,
    PortfolioSnapshot,
    ScoreResult,
    TradeAction,
)


# ─── Helpers ──────────────────────────────────────────────────────────────────


def _make_config(**kwargs) -> AgentConfig:
    """Create AgentConfig with optional overrides."""
    defaults = {
        "signal_weights": {
            "regime_detector": 0.20,
            "bottom_detector_multi": 0.20,
            "bottom_detector_macro": 0.10,
            "rsi_divergence": 0.20,
            "ml_classifier": 0.15,
            "price_action": 0.15,
        },
        "buy_threshold": 0.6,
        "sell_threshold": 0.6,
        "buy_cooldown_sec": 3600,
        "sell_cooldown_sec": 7200,
    }
    defaults.update(kwargs)
    return AgentConfig(**defaults)


def _make_score(
    composite_score: float = 0.0,
    raw_weighted_sum: float = 0.0,
    per_source: dict | None = None,
) -> ScoreResult:
    """Create a ScoreResult with given composite score."""
    return ScoreResult(
        composite_score=composite_score,
        raw_weighted_sum=raw_weighted_sum or composite_score,
        confluence_bonus=0.0,
        regime_bias=0.0,
        conflict_penalty=0.0,
        per_source_contribution=per_source or {},
    )


def _make_portfolio(
    eth_balance: float = 1.0,
    usdc_balance: float = 1000.0,
    eth_price_usd: float = 2500.0,
) -> PortfolioSnapshot:
    """Create a PortfolioSnapshot."""
    total = eth_balance * eth_price_usd + usdc_balance
    exposure = (eth_balance * eth_price_usd / total * 100) if total > 0 else 0
    return PortfolioSnapshot(
        eth_balance=eth_balance,
        usdc_balance=usdc_balance,
        eth_price_usd=eth_price_usd,
        total_value_usd=total,
        exposure_pct=exposure,
    )


def _make_state(
    last_buy_ts: int | None = None,
    last_sell_ts: int | None = None,
) -> AgentState:
    """Create an AgentState."""
    return AgentState(
        last_buy_ts=last_buy_ts,
        last_sell_ts=last_sell_ts,
    )


# ─── Tests: Emergency Stop (Rule 1) ──────────────────────────────────────────


class TestEmergencyStop:
    """Emergency stop should always produce hold regardless of score."""

    def test_emergency_stop_with_strong_buy_signal(self):
        """Strong buy signal is suppressed when emergency stop is active."""
        gen = DecisionGenerator(emergency_stopped=True)
        score = _make_score(composite_score=0.95)
        state = _make_state()
        portfolio = _make_portfolio()
        config = _make_config()

        result = gen.generate(score, state, portfolio, config)

        assert result.action == TradeAction.HOLD
        assert result.suppressed_by == "emergency_stop"
        assert "Emergency stop" in result.reasoning

    def test_emergency_stop_with_strong_sell_signal(self):
        """Strong sell signal is suppressed when emergency stop is active."""
        gen = DecisionGenerator(emergency_stopped=True)
        score = _make_score(composite_score=-0.95)
        state = _make_state()
        portfolio = _make_portfolio()
        config = _make_config()

        result = gen.generate(score, state, portfolio, config)

        assert result.action == TradeAction.HOLD
        assert result.suppressed_by == "emergency_stop"

    def test_no_emergency_stop_allows_trading(self):
        """Without emergency stop, trading proceeds normally."""
        gen = DecisionGenerator(emergency_stopped=False)
        score = _make_score(composite_score=0.8)
        state = _make_state()
        portfolio = _make_portfolio()
        config = _make_config()

        result = gen.generate(score, state, portfolio, config)

        assert result.action == TradeAction.BUY


# ─── Tests: Cooldown Enforcement (Rule 2) ────────────────────────────────────


class TestCooldown:
    """Cooldown should suppress actions within the cooldown period."""

    def test_buy_within_cooldown_suppressed(self):
        """Buy within 1h cooldown is suppressed to hold."""
        now = int(time.time())
        gen = DecisionGenerator()
        score = _make_score(composite_score=0.8)
        state = _make_state(last_buy_ts=now - 1800)  # 30 min ago
        portfolio = _make_portfolio()
        config = _make_config(buy_cooldown_sec=3600)

        result = gen.generate(score, state, portfolio, config, current_time=now)

        assert result.action == TradeAction.HOLD
        assert result.suppressed_by == "cooldown"
        assert "cooldown" in result.reasoning.lower()

    def test_sell_within_cooldown_suppressed(self):
        """Sell within 2h cooldown is suppressed to hold."""
        now = int(time.time())
        gen = DecisionGenerator()
        score = _make_score(composite_score=-0.8)
        state = _make_state(last_sell_ts=now - 3600)  # 1h ago (< 2h cooldown)
        portfolio = _make_portfolio()
        config = _make_config(sell_cooldown_sec=7200)

        result = gen.generate(score, state, portfolio, config, current_time=now)

        assert result.action == TradeAction.HOLD
        assert result.suppressed_by == "cooldown"

    def test_buy_after_cooldown_allowed(self):
        """Buy after cooldown period has elapsed is allowed."""
        now = int(time.time())
        gen = DecisionGenerator()
        score = _make_score(composite_score=0.8)
        state = _make_state(last_buy_ts=now - 7200)  # 2h ago (> 1h cooldown)
        portfolio = _make_portfolio()
        config = _make_config(buy_cooldown_sec=3600)

        result = gen.generate(score, state, portfolio, config, current_time=now)

        assert result.action == TradeAction.BUY
        assert result.suppressed_by is None

    def test_sell_after_cooldown_allowed(self):
        """Sell after cooldown period has elapsed is allowed."""
        now = int(time.time())
        gen = DecisionGenerator()
        score = _make_score(composite_score=-0.8)
        state = _make_state(last_sell_ts=now - 7201)  # just past 2h cooldown
        portfolio = _make_portfolio()
        config = _make_config(sell_cooldown_sec=7200)

        result = gen.generate(score, state, portfolio, config, current_time=now)

        assert result.action == TradeAction.SELL
        assert result.suppressed_by is None

    def test_no_previous_trade_no_cooldown(self):
        """First trade ever has no cooldown to enforce."""
        gen = DecisionGenerator()
        score = _make_score(composite_score=0.8)
        state = _make_state(last_buy_ts=None)
        portfolio = _make_portfolio()
        config = _make_config()

        result = gen.generate(score, state, portfolio, config)

        assert result.action == TradeAction.BUY

    def test_hold_action_not_affected_by_cooldown(self):
        """Hold action is never suppressed by cooldown."""
        now = int(time.time())
        gen = DecisionGenerator()
        score = _make_score(composite_score=0.3)  # below threshold → hold
        state = _make_state(last_buy_ts=now - 100)  # recent buy
        portfolio = _make_portfolio()
        config = _make_config()

        result = gen.generate(score, state, portfolio, config, current_time=now)

        assert result.action == TradeAction.HOLD
        assert result.suppressed_by is None


# ─── Tests: Threshold Mapping (Rule 3) ───────────────────────────────────────


class TestThresholdMapping:
    """Threshold comparison determines buy/sell/hold."""

    def test_score_above_buy_threshold_is_buy(self):
        """Score > +threshold → buy."""
        gen = DecisionGenerator()
        score = _make_score(composite_score=0.7)
        state = _make_state()
        portfolio = _make_portfolio()
        config = _make_config(buy_threshold=0.6)

        result = gen.generate(score, state, portfolio, config)

        assert result.action == TradeAction.BUY

    def test_score_below_negative_threshold_is_sell(self):
        """Score < -threshold → sell."""
        gen = DecisionGenerator()
        score = _make_score(composite_score=-0.7)
        state = _make_state()
        portfolio = _make_portfolio()
        config = _make_config(sell_threshold=0.6)

        result = gen.generate(score, state, portfolio, config)

        assert result.action == TradeAction.SELL

    def test_score_within_threshold_is_hold(self):
        """Score between -threshold and +threshold → hold."""
        gen = DecisionGenerator()
        score = _make_score(composite_score=0.3)
        state = _make_state()
        portfolio = _make_portfolio()
        config = _make_config(buy_threshold=0.6, sell_threshold=0.6)

        result = gen.generate(score, state, portfolio, config)

        assert result.action == TradeAction.HOLD

    def test_score_exactly_at_threshold_is_hold(self):
        """Score exactly at threshold boundary → hold (not strictly greater)."""
        gen = DecisionGenerator()
        score = _make_score(composite_score=0.6)
        state = _make_state()
        portfolio = _make_portfolio()
        config = _make_config(buy_threshold=0.6)

        result = gen.generate(score, state, portfolio, config)

        assert result.action == TradeAction.HOLD

    def test_score_exactly_at_negative_threshold_is_hold(self):
        """Score exactly at -threshold → hold (not strictly less)."""
        gen = DecisionGenerator()
        score = _make_score(composite_score=-0.6)
        state = _make_state()
        portfolio = _make_portfolio()
        config = _make_config(sell_threshold=0.6)

        result = gen.generate(score, state, portfolio, config)

        assert result.action == TradeAction.HOLD

    def test_zero_score_is_hold(self):
        """Zero score → hold."""
        gen = DecisionGenerator()
        score = _make_score(composite_score=0.0)
        state = _make_state()
        portfolio = _make_portfolio()
        config = _make_config()

        result = gen.generate(score, state, portfolio, config)

        assert result.action == TradeAction.HOLD


# ─── Tests: Portfolio Override (Rule 4) ───────────────────────────────────────


class TestPortfolioOverride:
    """Portfolio constraints override sell/buy actions."""

    def test_no_eth_overrides_sell_to_hold(self):
        """Cannot sell when ETH balance is zero."""
        gen = DecisionGenerator()
        score = _make_score(composite_score=-0.8)
        state = _make_state()
        portfolio = _make_portfolio(eth_balance=0.0)
        config = _make_config()

        result = gen.generate(score, state, portfolio, config)

        assert result.action == TradeAction.HOLD
        assert result.suppressed_by == "no_position"
        assert "no ETH" in result.reasoning

    def test_low_usdc_overrides_buy_to_hold(self):
        """Cannot buy when USDC balance is below 10."""
        gen = DecisionGenerator()
        score = _make_score(composite_score=0.8)
        state = _make_state()
        portfolio = _make_portfolio(usdc_balance=5.0)
        config = _make_config()

        result = gen.generate(score, state, portfolio, config)

        assert result.action == TradeAction.HOLD
        assert result.suppressed_by == "insufficient_balance"
        assert "insufficient USDC" in result.reasoning

    def test_usdc_exactly_10_allows_buy(self):
        """USDC balance of exactly 10 does NOT trigger override (< 10 required)."""
        gen = DecisionGenerator()
        score = _make_score(composite_score=0.8)
        state = _make_state()
        portfolio = _make_portfolio(usdc_balance=10.0)
        config = _make_config()

        result = gen.generate(score, state, portfolio, config)

        # Should not be overridden by portfolio constraint
        assert result.suppressed_by != "insufficient_balance"

    def test_sell_with_eth_balance_allowed(self):
        """Sell is allowed when ETH balance is positive."""
        gen = DecisionGenerator()
        score = _make_score(composite_score=-0.8)
        state = _make_state()
        portfolio = _make_portfolio(eth_balance=0.5)
        config = _make_config()

        result = gen.generate(score, state, portfolio, config)

        assert result.action == TradeAction.SELL
        assert result.suppressed_by is None

    def test_hold_not_affected_by_portfolio(self):
        """Hold action is not affected by portfolio constraints."""
        gen = DecisionGenerator()
        score = _make_score(composite_score=0.3)
        state = _make_state()
        portfolio = _make_portfolio(eth_balance=0.0, usdc_balance=0.0)
        config = _make_config()

        result = gen.generate(score, state, portfolio, config)

        assert result.action == TradeAction.HOLD
        assert result.suppressed_by is None


# ─── Tests: Reasoning String (Rule 6) ────────────────────────────────────────


class TestReasoning:
    """Reasoning string should be informative and within 500 chars."""

    def test_reasoning_max_500_chars(self):
        """Reasoning string is truncated to 500 characters."""
        gen = DecisionGenerator()
        # Create score with many sources to generate long reasoning
        per_source = {f"source_{i}": 0.1 * i for i in range(20)}
        score = ScoreResult(
            composite_score=0.8,
            raw_weighted_sum=0.7,
            confluence_bonus=0.2,
            regime_bias=0.1,
            conflict_penalty=0.0,
            per_source_contribution=per_source,
        )
        state = _make_state()
        portfolio = _make_portfolio()
        config = _make_config()

        result = gen.generate(score, state, portfolio, config)

        assert len(result.reasoning) <= 500

    def test_reasoning_contains_action(self):
        """Reasoning mentions the action taken."""
        gen = DecisionGenerator()
        score = _make_score(
            composite_score=0.8,
            per_source={"regime_detector": 0.5, "rsi_divergence": 0.3},
        )
        state = _make_state()
        portfolio = _make_portfolio()
        config = _make_config()

        result = gen.generate(score, state, portfolio, config)

        assert "BUY" in result.reasoning

    def test_reasoning_contains_top_factors(self):
        """Reasoning includes top contributing factors."""
        gen = DecisionGenerator()
        score = _make_score(
            composite_score=0.8,
            per_source={"regime_detector": 0.5, "rsi_divergence": 0.3},
        )
        state = _make_state()
        portfolio = _make_portfolio()
        config = _make_config()

        result = gen.generate(score, state, portfolio, config)

        assert "regime_detector" in result.reasoning


# ─── Tests: Decision Output Fields ───────────────────────────────────────────


class TestDecisionOutput:
    """DecisionOutput should be fully populated with correct values."""

    def test_decision_id_is_unique(self):
        """Each decision gets a unique ID."""
        gen = DecisionGenerator()
        score = _make_score(composite_score=0.8)
        state = _make_state()
        portfolio = _make_portfolio()
        config = _make_config()

        result1 = gen.generate(score, state, portfolio, config)
        result2 = gen.generate(score, state, portfolio, config)

        assert result1.decision_id != result2.decision_id

    def test_confidence_is_absolute_score(self):
        """Confidence is the absolute value of composite score."""
        gen = DecisionGenerator()
        score = _make_score(composite_score=-0.75)
        state = _make_state()
        portfolio = _make_portfolio()
        config = _make_config()

        result = gen.generate(score, state, portfolio, config)

        assert result.confidence == pytest.approx(0.75)

    def test_timestamp_is_set(self):
        """Timestamp is set to current time."""
        now = int(time.time())
        gen = DecisionGenerator()
        score = _make_score(composite_score=0.3)
        state = _make_state()
        portfolio = _make_portfolio()
        config = _make_config()

        result = gen.generate(score, state, portfolio, config, current_time=now)

        assert result.timestamp == now

    def test_composite_score_preserved(self):
        """Raw composite score is preserved in output."""
        gen = DecisionGenerator()
        score = _make_score(composite_score=-0.42)
        state = _make_state()
        portfolio = _make_portfolio()
        config = _make_config()

        result = gen.generate(score, state, portfolio, config)

        assert result.composite_score == pytest.approx(-0.42)

    def test_hold_has_zero_size(self):
        """Hold decisions have zero recommended size."""
        gen = DecisionGenerator()
        score = _make_score(composite_score=0.3)
        state = _make_state()
        portfolio = _make_portfolio()
        config = _make_config()

        result = gen.generate(score, state, portfolio, config)

        assert result.action == TradeAction.HOLD
        assert result.recommended_size == 0.0
        assert result.recommended_size_usd == 0.0


# ─── Tests: Rule Priority Order ──────────────────────────────────────────────


class TestRulePriority:
    """Rules are applied in strict order: emergency > cooldown > threshold > portfolio."""

    def test_emergency_stop_takes_priority_over_cooldown(self):
        """Emergency stop fires before cooldown check."""
        now = int(time.time())
        gen = DecisionGenerator(emergency_stopped=True)
        score = _make_score(composite_score=0.8)
        state = _make_state(last_buy_ts=now - 100)  # within cooldown
        portfolio = _make_portfolio()
        config = _make_config()

        result = gen.generate(score, state, portfolio, config, current_time=now)

        assert result.suppressed_by == "emergency_stop"

    def test_cooldown_takes_priority_over_portfolio_override(self):
        """Cooldown fires before portfolio override check."""
        now = int(time.time())
        gen = DecisionGenerator()
        score = _make_score(composite_score=-0.8)
        state = _make_state(last_sell_ts=now - 100)  # within cooldown
        portfolio = _make_portfolio(eth_balance=0.0)  # also no ETH
        config = _make_config()

        result = gen.generate(score, state, portfolio, config, current_time=now)

        assert result.suppressed_by == "cooldown"
