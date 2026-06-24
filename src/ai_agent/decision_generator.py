"""Decision Generator for the Trading Decision Agent.

Applies threshold logic, cooldown enforcement, portfolio overrides,
and emergency stop checks to produce a final DecisionOutput from
a composite score.

Requirements covered: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 7.7
"""

from __future__ import annotations

import logging
import time
import uuid
from typing import Optional

from src.ai_agent.models import (
    AgentConfig,
    AgentState,
    DecisionOutput,
    PortfolioSnapshot,
    ScoreResult,
    SizeResult,
    TradeAction,
)

logger = logging.getLogger("ai_agent.decision_generator")


class DecisionGenerator:
    """Generate trading decisions from composite score.

    Applies business rules in strict order:
    1. Emergency stop check → hold
    2. Cooldown check → suppress to hold
    3. Threshold comparison → buy/sell/hold
    4. Portfolio override → no ETH can't sell, no USDC can't buy
    5. Position sizing via PositionSizer
    6. Build reasoning string (max 500 chars)

    Produces a fully populated DecisionOutput with unique decision_id.
    """

    def __init__(self, emergency_stopped: bool = False) -> None:
        """Initialize the decision generator.

        Parameters
        ----------
        emergency_stopped : bool
            Whether the emergency stop is currently active.
            This can be updated externally by the orchestrator.
        """
        self.emergency_stopped = emergency_stopped

    def generate(
        self,
        score: ScoreResult,
        state: AgentState,
        portfolio: PortfolioSnapshot,
        config: AgentConfig,
        current_time: Optional[int] = None,
    ) -> DecisionOutput:
        """Generate decision with all business rules applied.

        Rules are applied in order. The first rule that triggers
        determines the final action (with possible suppression).

        Parameters
        ----------
        score : ScoreResult
            Composite score result from the scorer.
        state : AgentState
            Current runtime state (last buy/sell timestamps).
        portfolio : PortfolioSnapshot
            Current portfolio balances and exposure.
        config : AgentConfig
            Agent configuration with thresholds and cooldowns.
        current_time : int | None
            Current UTC epoch seconds. Defaults to time.time() if None.

        Returns
        -------
        DecisionOutput
            Complete decision with action, confidence, size, reasoning.
        """
        now = current_time if current_time is not None else int(time.time())
        decision_id = str(uuid.uuid4())
        confidence = abs(score.composite_score)

        # Rule 1: Emergency stop
        if self.emergency_stopped:
            return self._build_output(
                action=TradeAction.HOLD,
                confidence=confidence,
                composite_score=score.composite_score,
                recommended_size=0.0,
                recommended_size_usd=0.0,
                reasoning="Emergency stop is active. All trading halted.",
                timestamp=now,
                decision_id=decision_id,
                suppressed_by="emergency_stop",
            )

        # Rule 2: Determine raw action from threshold
        raw_action = self._apply_threshold(score.composite_score, config)

        # Rule 3: Check cooldown (suppress to hold if within cooldown)
        cooldown_suppression = self._check_cooldown(raw_action, state, config, now)
        if cooldown_suppression is not None:
            return self._build_output(
                action=TradeAction.HOLD,
                confidence=confidence,
                composite_score=score.composite_score,
                recommended_size=0.0,
                recommended_size_usd=0.0,
                reasoning=cooldown_suppression,
                timestamp=now,
                decision_id=decision_id,
                suppressed_by="cooldown",
            )

        # Rule 4: Portfolio override
        portfolio_override = self._check_portfolio_override(
            raw_action, portfolio
        )
        if portfolio_override is not None:
            return self._build_output(
                action=TradeAction.HOLD,
                confidence=confidence,
                composite_score=score.composite_score,
                recommended_size=0.0,
                recommended_size_usd=0.0,
                reasoning=portfolio_override[1],
                timestamp=now,
                decision_id=decision_id,
                suppressed_by=portfolio_override[0],
            )

        # Rule 5: Position sizing
        size_result = self._calculate_position_size(
            raw_action, confidence, portfolio, config, score
        )

        # If position size is too small, override to hold
        if size_result.too_small:
            return self._build_output(
                action=TradeAction.HOLD,
                confidence=confidence,
                composite_score=score.composite_score,
                recommended_size=0.0,
                recommended_size_usd=0.0,
                reasoning="Trade size too small (below 10 USDC minimum).",
                timestamp=now,
                decision_id=decision_id,
                suppressed_by="size_too_small",
            )

        # Rule 6: Build reasoning string
        reasoning = self._build_reasoning(score, raw_action, confidence, config)

        return self._build_output(
            action=raw_action,
            confidence=confidence,
            composite_score=score.composite_score,
            recommended_size=size_result.recommended_pct,
            recommended_size_usd=size_result.recommended_usd,
            reasoning=reasoning,
            timestamp=now,
            decision_id=decision_id,
            suppressed_by=None,
        )

    def _apply_threshold(
        self, composite_score: float, config: AgentConfig
    ) -> TradeAction:
        """Determine action from composite score vs thresholds.

        Buy if score > +buy_threshold
        Sell if score < -sell_threshold
        Hold otherwise
        """
        if composite_score > config.buy_threshold:
            return TradeAction.BUY
        elif composite_score < -config.sell_threshold:
            return TradeAction.SELL
        else:
            return TradeAction.HOLD

    def _check_cooldown(
        self,
        action: TradeAction,
        state: AgentState,
        config: AgentConfig,
        now: int,
    ) -> Optional[str]:
        """Check if action is within cooldown period.

        Returns reasoning string if suppressed, None otherwise.
        """
        if action == TradeAction.BUY and state.last_buy_ts is not None:
            elapsed = now - state.last_buy_ts
            if elapsed < config.buy_cooldown_sec:
                remaining = config.buy_cooldown_sec - elapsed
                remaining_min = remaining // 60
                return (
                    f"Buy suppressed: cooldown active. "
                    f"{remaining_min}min remaining of {config.buy_cooldown_sec // 60}min cooldown."
                )

        if action == TradeAction.SELL and state.last_sell_ts is not None:
            elapsed = now - state.last_sell_ts
            if elapsed < config.sell_cooldown_sec:
                remaining = config.sell_cooldown_sec - elapsed
                remaining_min = remaining // 60
                return (
                    f"Sell suppressed: cooldown active. "
                    f"{remaining_min}min remaining of {config.sell_cooldown_sec // 60}min cooldown."
                )

        return None

    def _check_portfolio_override(
        self,
        action: TradeAction,
        portfolio: PortfolioSnapshot,
    ) -> Optional[tuple[str, str]]:
        """Check portfolio constraints that override the action.

        Returns (suppression_reason_key, reasoning_string) if overridden,
        None otherwise.
        """
        if action == TradeAction.SELL and portfolio.eth_balance <= 0:
            return (
                "no_position",
                "Sell overridden to hold: no ETH position to sell.",
            )

        if action == TradeAction.BUY and portfolio.usdc_balance < 10.0:
            return (
                "insufficient_balance",
                f"Buy overridden to hold: insufficient USDC balance "
                f"({portfolio.usdc_balance:.2f} USDC < 10 USDC minimum).",
            )

        return None

    def _calculate_position_size(
        self,
        action: TradeAction,
        confidence: float,
        portfolio: PortfolioSnapshot,
        config: AgentConfig,
        score: ScoreResult,
    ) -> SizeResult:
        """Calculate position size using PositionSizer.

        Attempts to import and use the PositionSizer class.
        Falls back to a simple linear calculation if unavailable.
        """
        if action == TradeAction.HOLD:
            return SizeResult(
                recommended_pct=0.0,
                recommended_usd=0.0,
                base_pct=0.0,
                regime_adjustment=1.0,
                exposure_adjustment=1.0,
            )

        try:
            from src.ai_agent.position_sizer import PositionSizer

            sizer = PositionSizer()

            # Determine regime info from score's per_source_contribution
            regime = "unknown"
            regime_confidence = 0.0
            regime_contribution = score.per_source_contribution.get(
                "regime_detector", 0.0
            )
            if regime_contribution > 0:
                regime = "trending_up"
                regime_confidence = abs(regime_contribution)
            elif regime_contribution < 0:
                regime = "trending_down"
                regime_confidence = abs(regime_contribution)

            return sizer.calculate(
                action=action.value,
                confidence=confidence,
                regime=regime,
                regime_confidence=regime_confidence,
                portfolio=portfolio,
                config=config,
            )
        except (ImportError, AttributeError):
            # Fallback: simple linear sizing
            return self._fallback_position_size(
                action, confidence, portfolio, config
            )

    def _fallback_position_size(
        self,
        action: TradeAction,
        confidence: float,
        portfolio: PortfolioSnapshot,
        config: AgentConfig,
    ) -> SizeResult:
        """Fallback position sizing when PositionSizer is unavailable.

        Uses simple linear interpolation between min and max size.
        """
        threshold = (
            config.buy_threshold
            if action == TradeAction.BUY
            else config.sell_threshold
        )

        # Linear interpolation: min_size at threshold, max_size at 1.0
        if confidence <= threshold:
            base_pct = config.min_size_pct
        elif threshold >= 1.0:
            base_pct = config.min_size_pct
        else:
            t = (confidence - threshold) / (1.0 - threshold)
            base_pct = config.min_size_pct + t * (
                config.max_size_pct - config.min_size_pct
            )

        # Cap at absolute max
        recommended_pct = min(base_pct, config.absolute_max_pct)

        # Calculate USD value
        available_balance = (
            portfolio.usdc_balance
            if action == TradeAction.BUY
            else portfolio.eth_balance * portfolio.eth_price_usd
        )
        recommended_usd = available_balance * (recommended_pct / 100.0)

        # Check minimum trade size
        too_small = recommended_usd < config.min_trade_usd

        return SizeResult(
            recommended_pct=recommended_pct,
            recommended_usd=recommended_usd,
            base_pct=base_pct,
            regime_adjustment=1.0,
            exposure_adjustment=1.0,
            capped=recommended_pct >= config.absolute_max_pct,
            too_small=too_small,
        )

    def _build_reasoning(
        self,
        score: ScoreResult,
        action: TradeAction,
        confidence: float,
        config: AgentConfig,
    ) -> str:
        """Build human-readable reasoning string (max 500 chars).

        Includes top contributing factors from the score breakdown.
        """
        parts: list[str] = []

        # Action summary
        parts.append(
            f"{action.value.upper()} signal (score={score.composite_score:.3f}, "
            f"confidence={confidence:.1%})"
        )

        # Top contributing sources (sorted by absolute contribution)
        if score.per_source_contribution:
            sorted_sources = sorted(
                score.per_source_contribution.items(),
                key=lambda x: abs(x[1]),
                reverse=True,
            )
            top_sources = sorted_sources[:3]
            source_parts = []
            for source, contrib in top_sources:
                direction = "+" if contrib >= 0 else ""
                source_parts.append(f"{source}={direction}{contrib:.3f}")
            parts.append("Top factors: " + ", ".join(source_parts))

        # Adjustments
        adjustments = []
        if score.confluence_bonus > 0:
            adjustments.append(f"confluence +{score.confluence_bonus:.0%}")
        if score.regime_bias != 0:
            adjustments.append(
                f"regime {'+'if score.regime_bias > 0 else ''}{score.regime_bias:.2f}"
            )
        if score.conflict_penalty > 0:
            adjustments.append(f"conflict -{score.conflict_penalty:.0%}")
        if adjustments:
            parts.append("Adj: " + ", ".join(adjustments))

        reasoning = ". ".join(parts)

        # Truncate to 500 chars
        if len(reasoning) > 500:
            reasoning = reasoning[:497] + "..."

        return reasoning

    def _build_output(
        self,
        action: TradeAction,
        confidence: float,
        composite_score: float,
        recommended_size: float,
        recommended_size_usd: float,
        reasoning: str,
        timestamp: int,
        decision_id: str,
        suppressed_by: Optional[str],
    ) -> DecisionOutput:
        """Construct a DecisionOutput with all fields populated."""
        output = DecisionOutput(
            action=action,
            confidence=confidence,
            composite_score=composite_score,
            recommended_size=recommended_size,
            recommended_size_usd=recommended_size_usd,
            reasoning=reasoning,
            timestamp=timestamp,
            decision_id=decision_id,
            suppressed_by=suppressed_by,
        )

        logger.info(
            "Decision: %s (confidence=%.3f, score=%.3f, size=%.1f%%, "
            "suppressed_by=%s)",
            output.action.value,
            output.confidence,
            output.composite_score,
            output.recommended_size,
            output.suppressed_by,
        )

        return output
