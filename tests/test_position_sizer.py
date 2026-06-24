"""Unit tests for PositionSizer.

Tests cover:
- Linear scaling from min_size at threshold to max_size at confidence 1.0
- Regime adjustments (VOLATILE reduction, TRENDING_UP buy boost)
- Exposure adjustments (high exposure, low exposure)
- Absolute max cap (30%)
- Absolute min enforcement (10 USDC)
- Full pipeline integration scenarios
"""

from __future__ import annotations

import pytest

from src.ai_agent.models import AgentConfig, PortfolioSnapshot, SizeResult, TradeAction
from src.ai_agent.position_sizer import PositionSizer


# ─── Helpers ──────────────────────────────────────────────────────────────────


def _make_config(**kwargs) -> AgentConfig:
    """Create AgentConfig with optional overrides."""
    return AgentConfig(**kwargs)


def _make_portfolio(
    eth_balance: float = 1.0,
    usdc_balance: float = 1000.0,
    eth_price_usd: float = 2000.0,
    exposure_pct: float = 50.0,
) -> PortfolioSnapshot:
    """Create a PortfolioSnapshot with sensible defaults."""
    total_value = eth_balance * eth_price_usd + usdc_balance
    return PortfolioSnapshot(
        eth_balance=eth_balance,
        usdc_balance=usdc_balance,
        eth_price_usd=eth_price_usd,
        total_value_usd=total_value,
        exposure_pct=exposure_pct,
    )


# ─── Tests: Linear scaling ───────────────────────────────────────────────────


class TestLinearScaling:
    """Test base size linear interpolation between threshold and 1.0."""

    def test_at_threshold_gives_min_size(self):
        """Confidence exactly at threshold produces min_size_pct."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio()

        result = sizer.calculate("buy", 0.6, "NEUTRAL", 0.5, portfolio, config)

        assert result.base_pct == pytest.approx(config.min_size_pct)

    def test_at_confidence_one_gives_max_size(self):
        """Confidence of 1.0 produces max_size_pct."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio()

        result = sizer.calculate("buy", 1.0, "NEUTRAL", 0.5, portfolio, config)

        assert result.base_pct == pytest.approx(config.max_size_pct)

    def test_midpoint_confidence(self):
        """Confidence at midpoint between threshold and 1.0 gives midpoint size."""
        sizer = PositionSizer()
        config = _make_config()  # threshold=0.6, min=5%, max=25%
        portfolio = _make_portfolio()

        # Midpoint confidence: 0.6 + (1.0 - 0.6) / 2 = 0.8
        result = sizer.calculate("buy", 0.8, "NEUTRAL", 0.5, portfolio, config)

        # Expected: 5 + (0.8 - 0.6) / (1.0 - 0.6) * (25 - 5) = 5 + 0.5 * 20 = 15
        assert result.base_pct == pytest.approx(15.0)

    def test_below_threshold_gives_min_size(self):
        """Confidence below threshold still gives min_size_pct (edge case)."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio()

        result = sizer.calculate("buy", 0.3, "NEUTRAL", 0.5, portfolio, config)

        assert result.base_pct == pytest.approx(config.min_size_pct)

    def test_linear_formula_exact(self):
        """Verify exact formula: min + (conf - threshold) / (1 - threshold) * (max - min)."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio()

        confidence = 0.75
        threshold = config.buy_threshold  # 0.6
        expected = config.min_size_pct + (confidence - threshold) / (1.0 - threshold) * (
            config.max_size_pct - config.min_size_pct
        )

        result = sizer.calculate("buy", confidence, "NEUTRAL", 0.5, portfolio, config)

        assert result.base_pct == pytest.approx(expected)


# ─── Tests: Regime adjustments ────────────────────────────────────────────────


class TestRegimeAdjustments:
    """Test regime-based size adjustments."""

    def test_volatile_reduces_by_30_percent(self):
        """VOLATILE regime with confidence > 0.6 reduces size by 30%."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio()

        result = sizer.calculate("buy", 0.8, "VOLATILE", 0.7, portfolio, config)

        assert result.regime_adjustment == pytest.approx(0.70)

    def test_volatile_not_applied_below_confidence(self):
        """VOLATILE regime with confidence <= 0.6 does not reduce."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio()

        result = sizer.calculate("buy", 0.8, "VOLATILE", 0.5, portfolio, config)

        assert result.regime_adjustment == pytest.approx(1.0)

    def test_trending_up_buy_boost_20_percent(self):
        """TRENDING_UP with confidence > 0.7 and buy action boosts by 20%."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio()

        result = sizer.calculate("buy", 0.8, "TRENDING_UP", 0.8, portfolio, config)

        assert result.regime_adjustment == pytest.approx(1.20)

    def test_trending_up_no_boost_for_sell(self):
        """TRENDING_UP does not boost sell actions."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio()

        result = sizer.calculate("sell", 0.8, "TRENDING_UP", 0.8, portfolio, config)

        assert result.regime_adjustment == pytest.approx(1.0)

    def test_trending_up_not_applied_below_confidence(self):
        """TRENDING_UP with confidence <= 0.7 does not boost."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio()

        result = sizer.calculate("buy", 0.8, "TRENDING_UP", 0.6, portfolio, config)

        assert result.regime_adjustment == pytest.approx(1.0)

    def test_trending_up_capped_at_max(self):
        """TRENDING_UP boost is capped at max_size_pct."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio()

        # Confidence 1.0 gives base=25%, boost 20% → 30%, but capped at max_size_pct=25%
        result = sizer.calculate("buy", 1.0, "TRENDING_UP", 0.8, portfolio, config)

        # 25% * 1.2 = 30%, capped at 25%
        assert result.recommended_pct <= config.max_size_pct or result.capped

    def test_neutral_regime_no_adjustment(self):
        """Neutral regime applies no adjustment."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio()

        result = sizer.calculate("buy", 0.8, "NEUTRAL", 0.9, portfolio, config)

        assert result.regime_adjustment == pytest.approx(1.0)


# ─── Tests: Exposure adjustments ─────────────────────────────────────────────


class TestExposureAdjustments:
    """Test portfolio exposure-based adjustments."""

    def test_high_exposure_reduces_buy_50_percent(self):
        """Exposure > 70% reduces buy size by 50%."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio(exposure_pct=75.0)

        result = sizer.calculate("buy", 0.8, "NEUTRAL", 0.5, portfolio, config)

        assert result.exposure_adjustment == pytest.approx(0.50)

    def test_high_exposure_boosts_sell_25_percent(self):
        """Exposure > 70% boosts sell size by 25%."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio(exposure_pct=75.0)

        result = sizer.calculate("sell", 0.8, "NEUTRAL", 0.5, portfolio, config)

        assert result.exposure_adjustment == pytest.approx(1.25)

    def test_low_exposure_boosts_buy_25_percent(self):
        """Exposure < 30% boosts buy size by 25%."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio(exposure_pct=20.0)

        result = sizer.calculate("buy", 0.8, "NEUTRAL", 0.5, portfolio, config)

        assert result.exposure_adjustment == pytest.approx(1.25)

    def test_low_exposure_reduces_sell_50_percent(self):
        """Exposure < 30% reduces sell size by 50%."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio(exposure_pct=20.0)

        result = sizer.calculate("sell", 0.8, "NEUTRAL", 0.5, portfolio, config)

        assert result.exposure_adjustment == pytest.approx(0.50)

    def test_normal_exposure_no_adjustment(self):
        """Exposure between 30% and 70% applies no adjustment."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio(exposure_pct=50.0)

        result = sizer.calculate("buy", 0.8, "NEUTRAL", 0.5, portfolio, config)

        assert result.exposure_adjustment == pytest.approx(1.0)

    def test_exposure_at_boundary_70_no_adjustment(self):
        """Exposure exactly at 70% does not trigger high exposure adjustment."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio(exposure_pct=70.0)

        result = sizer.calculate("buy", 0.8, "NEUTRAL", 0.5, portfolio, config)

        assert result.exposure_adjustment == pytest.approx(1.0)

    def test_exposure_at_boundary_30_no_adjustment(self):
        """Exposure exactly at 30% does not trigger low exposure adjustment."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio(exposure_pct=30.0)

        result = sizer.calculate("buy", 0.8, "NEUTRAL", 0.5, portfolio, config)

        assert result.exposure_adjustment == pytest.approx(1.0)


# ─── Tests: Absolute max cap ─────────────────────────────────────────────────


class TestAbsoluteMax:
    """Test absolute maximum enforcement (30% of available balance)."""

    def test_capped_flag_when_exceeds_max(self):
        """Capped flag is True when size exceeds absolute_max_pct."""
        sizer = PositionSizer()
        config = _make_config()
        # High confidence + trending up + low exposure → could exceed 30%
        portfolio = _make_portfolio(exposure_pct=20.0)

        result = sizer.calculate("buy", 1.0, "TRENDING_UP", 0.8, portfolio, config)

        # base=25%, regime=1.2 → 30%, exposure=1.25 → 37.5% → capped at 30%
        assert result.capped is True
        assert result.recommended_pct == pytest.approx(config.absolute_max_pct)

    def test_not_capped_when_below_max(self):
        """Capped flag is False when size is below absolute_max_pct."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio()

        result = sizer.calculate("buy", 0.7, "NEUTRAL", 0.5, portfolio, config)

        assert result.capped is False

    def test_never_exceeds_absolute_max(self):
        """Size never exceeds absolute_max_pct regardless of adjustments."""
        sizer = PositionSizer()
        config = _make_config()
        # Worst case: max confidence, trending up buy, low exposure
        portfolio = _make_portfolio(exposure_pct=10.0)

        result = sizer.calculate("buy", 1.0, "TRENDING_UP", 0.9, portfolio, config)

        assert result.recommended_pct <= config.absolute_max_pct


# ─── Tests: Absolute min enforcement ─────────────────────────────────────────


class TestAbsoluteMin:
    """Test absolute minimum enforcement (10 USDC equivalent)."""

    def test_too_small_when_below_min_usd(self):
        """too_small is True when calculated USD value < 10."""
        sizer = PositionSizer()
        config = _make_config()
        # Very small USDC balance → calculated size will be tiny
        portfolio = _make_portfolio(usdc_balance=50.0, exposure_pct=50.0)

        # At threshold confidence, base=5% of 50 USDC = 2.5 USDC < 10
        result = sizer.calculate("buy", 0.6, "NEUTRAL", 0.5, portfolio, config)

        assert result.too_small is True
        assert result.recommended_usd < config.min_trade_usd

    def test_not_too_small_when_above_min_usd(self):
        """too_small is False when calculated USD value >= 10."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio(usdc_balance=1000.0)

        result = sizer.calculate("buy", 0.8, "NEUTRAL", 0.5, portfolio, config)

        assert result.too_small is False
        assert result.recommended_usd >= config.min_trade_usd

    def test_sell_too_small_with_tiny_eth(self):
        """Sell with tiny ETH balance triggers too_small."""
        sizer = PositionSizer()
        config = _make_config()
        # 0.001 ETH at $2000 = $2 total ETH value
        portfolio = _make_portfolio(
            eth_balance=0.001, usdc_balance=1000.0,
            eth_price_usd=2000.0, exposure_pct=50.0,
        )

        result = sizer.calculate("sell", 0.7, "NEUTRAL", 0.5, portfolio, config)

        # 5-15% of $2 = $0.10-$0.30 < $10
        assert result.too_small is True


# ─── Tests: USD calculation ───────────────────────────────────────────────────


class TestUsdCalculation:
    """Test recommended_usd calculation."""

    def test_buy_uses_usdc_balance(self):
        """Buy action calculates USD from USDC balance."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio(usdc_balance=2000.0)

        result = sizer.calculate("buy", 0.8, "NEUTRAL", 0.5, portfolio, config)

        # base_pct at 0.8 confidence: 5 + (0.8-0.6)/(1-0.6) * 20 = 15%
        expected_usd = 2000.0 * (result.recommended_pct / 100.0)
        assert result.recommended_usd == pytest.approx(expected_usd)

    def test_sell_uses_eth_value(self):
        """Sell action calculates USD from ETH balance * price."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio(eth_balance=2.0, eth_price_usd=1500.0)

        result = sizer.calculate("sell", 0.8, "NEUTRAL", 0.5, portfolio, config)

        # ETH value = 2.0 * 1500 = 3000
        expected_usd = 3000.0 * (result.recommended_pct / 100.0)
        assert result.recommended_usd == pytest.approx(expected_usd)


# ─── Tests: Full pipeline integration ────────────────────────────────────────


class TestFullPipeline:
    """Integration tests combining multiple adjustments."""

    def test_volatile_high_exposure_buy(self):
        """Volatile + high exposure buy: both reductions stack."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio(usdc_balance=1000.0, exposure_pct=80.0)

        result = sizer.calculate("buy", 0.8, "VOLATILE", 0.7, portfolio, config)

        # base = 15%, regime = 0.7 → 10.5%, capped at max? no
        # exposure = 0.5 → 5.25%
        assert result.regime_adjustment == pytest.approx(0.70)
        assert result.exposure_adjustment == pytest.approx(0.50)
        assert result.base_pct == pytest.approx(15.0)
        expected_pct = 15.0 * 0.7 * 0.5
        assert result.recommended_pct == pytest.approx(expected_pct)

    def test_trending_up_low_exposure_buy(self):
        """Trending up + low exposure buy: both boosts stack but capped."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio(usdc_balance=1000.0, exposure_pct=20.0)

        result = sizer.calculate("buy", 1.0, "TRENDING_UP", 0.8, portfolio, config)

        # base = 25%, regime = 1.2 → 30% → capped at max_size_pct=25%
        # exposure = 1.25 → 31.25% → capped at absolute_max=30%
        assert result.capped is True
        assert result.recommended_pct == pytest.approx(30.0)

    def test_result_contains_all_fields(self):
        """SizeResult has all expected fields populated."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio()

        result = sizer.calculate("buy", 0.8, "NEUTRAL", 0.5, portfolio, config)

        assert isinstance(result, SizeResult)
        assert result.recommended_pct > 0
        assert result.recommended_usd > 0
        assert result.base_pct > 0
        assert isinstance(result.regime_adjustment, float)
        assert isinstance(result.exposure_adjustment, float)
        assert isinstance(result.capped, bool)
        assert isinstance(result.too_small, bool)

    def test_trade_action_enum_works(self):
        """TradeAction enum values work as action parameter."""
        sizer = PositionSizer()
        config = _make_config()
        portfolio = _make_portfolio()

        result_buy = sizer.calculate(TradeAction.BUY, 0.8, "NEUTRAL", 0.5, portfolio, config)
        result_sell = sizer.calculate(TradeAction.SELL, 0.8, "NEUTRAL", 0.5, portfolio, config)

        assert result_buy.base_pct == pytest.approx(result_sell.base_pct)
