"""Position sizing logic for the Trading Decision Agent.

Calculates recommended trade size based on confidence level, market regime,
and current portfolio exposure. Implements linear scaling with regime and
exposure adjustments, enforcing absolute min/max bounds.

Requirements: 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 4.7
"""

from __future__ import annotations

from src.ai_agent.models import AgentConfig, PortfolioSnapshot, SizeResult, TradeAction


class PositionSizer:
    """Calculate recommended trade size as percentage of available balance.

    Linear scaling from min_size_pct (at confidence threshold) to max_size_pct
    (at confidence 1.0), with adjustments for regime and portfolio exposure.
    """

    def calculate(
        self,
        action: str,
        confidence: float,
        regime: str,
        regime_confidence: float,
        portfolio: PortfolioSnapshot,
        config: AgentConfig,
    ) -> SizeResult:
        """Calculate position size with full breakdown.

        Args:
            action: Trade action ("buy" or "sell").
            confidence: Decision confidence (0.0 to 1.0).
            regime: Current market regime (e.g., "VOLATILE", "TRENDING_UP").
            regime_confidence: Confidence of regime detection (0.0 to 1.0).
            portfolio: Current portfolio snapshot.
            config: Agent configuration with sizing parameters.

        Returns:
            SizeResult with recommended size and adjustment breakdown.
        """
        threshold = (
            config.buy_threshold if action == TradeAction.BUY or action == "buy"
            else config.sell_threshold
        )

        # Step 1: Linear scaling from min_size at threshold to max_size at 1.0
        # Formula: base_size = min_size + (confidence - threshold) / (1.0 - threshold) * (max_size - min_size)
        if confidence <= threshold:
            # Below threshold — shouldn't normally reach here, but handle gracefully
            base_pct = config.min_size_pct
        elif threshold >= 1.0:
            # Edge case: threshold is 1.0, avoid division by zero
            base_pct = config.min_size_pct
        else:
            scale = (confidence - threshold) / (1.0 - threshold)
            base_pct = config.min_size_pct + scale * (config.max_size_pct - config.min_size_pct)

        # Step 2: Regime adjustments
        regime_adjustment = 1.0  # neutral multiplier

        if regime.upper() == "VOLATILE" and regime_confidence > 0.6:
            # Reduce by 30% for volatile markets (Req 4.2)
            regime_adjustment = 1.0 - config.volatile_size_reduction

        elif regime.upper() == "TRENDING_UP" and regime_confidence > 0.7:
            if action == TradeAction.BUY or action == "buy":
                # Increase by 20% for trending up + buy (Req 4.3)
                regime_adjustment = 1.0 + config.trending_up_buy_boost

        adjusted_pct = base_pct * regime_adjustment

        # Cap at max_size_pct after regime adjustment (Req 4.3 "capped at max")
        if adjusted_pct > config.max_size_pct:
            adjusted_pct = config.max_size_pct

        # Step 3: Exposure adjustments (Req 4.6, 4.7)
        exposure_adjustment = 1.0  # neutral multiplier
        is_buy = action == TradeAction.BUY or action == "buy"

        if portfolio.exposure_pct > config.high_exposure_threshold:
            # High exposure (>70%): reduce buy 50%, boost sell 25%
            if is_buy:
                exposure_adjustment = 1.0 - config.high_exposure_buy_reduction
            else:
                exposure_adjustment = 1.0 + config.high_exposure_sell_boost

        elif portfolio.exposure_pct < config.low_exposure_threshold:
            # Low exposure (<30%): boost buy 25%, reduce sell 50%
            if is_buy:
                exposure_adjustment = 1.0 + config.low_exposure_buy_boost
            else:
                exposure_adjustment = 1.0 - config.low_exposure_sell_reduction

        adjusted_pct *= exposure_adjustment

        # Step 4: Enforce absolute max (30% of available balance) (Req 4.4)
        capped = False
        if adjusted_pct > config.absolute_max_pct:
            adjusted_pct = config.absolute_max_pct
            capped = True

        # Step 5: Calculate USD value
        available_balance = (
            portfolio.usdc_balance if is_buy
            else portfolio.eth_balance * portfolio.eth_price_usd
        )
        recommended_usd = available_balance * (adjusted_pct / 100.0)

        # Step 6: Enforce absolute min (10 USDC equivalent) (Req 4.5)
        too_small = recommended_usd < config.min_trade_usd

        return SizeResult(
            recommended_pct=adjusted_pct,
            recommended_usd=recommended_usd,
            base_pct=base_pct,
            regime_adjustment=regime_adjustment,
            exposure_adjustment=exposure_adjustment,
            capped=capped,
            too_small=too_small,
        )
