"""Swing Policy Bridge — connects bottom detector to accumulator_swing.

This module bridges the bottom detector's buy recommendations to the existing
``accumulator_swing`` system. It does NOT bypass any existing safety logic;
instead, it checks the swing policy's safety guards (emergency stop, cooldown,
daily trade limit, minimum trade size) and returns a SwingDecision indicating
whether the trade was accepted or rejected (and why).

The bridge constructs a shallow-buy request and lets the swing policy state
machine validate it, ensuring all existing risk management is preserved.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from src.accumulator_swing.policy import (
    SwingAction,
    SwingDecision,
    SwingPolicyConfig,
    SwingPolicyState,
    _hours_since,
)
from src.bottom_detector.models import ConfluenceResult


@dataclass
class BuyRecommendation:
    """A buy recommendation from the bottom detector.

    Attributes
    ----------
    confluence_score : float
        The confluence score that triggered this recommendation (0.0–1.0).
    tranche_usd : float
        The computed dollar amount to buy.
    signal_details : dict
        Signal strengths and metadata for logging/audit.
    eval_timestamp : int
        Unix timestamp of the evaluation that produced this recommendation.
    """

    confluence_score: float
    tranche_usd: float
    signal_details: dict = field(default_factory=dict)
    eval_timestamp: int = 0


class SwingPolicyBridge:
    """Bridges BottomDetector recommendations to the existing swing policy.

    This class checks the swing policy's safety guards before allowing a
    bottom-detector buy to proceed. It does NOT bypass any existing safety
    logic — emergency stop, cooldown, daily trade limit, and minimum trade
    size are all enforced by delegating to the swing policy state.

    Usage
    -----
    >>> bridge = SwingPolicyBridge()
    >>> decision = bridge.submit_buy_recommendation(
    ...     confluence_result=result,
    ...     swing_state=state,
    ...     swing_config=config,
    ...     usdc_balance=1000.0,
    ...     equity_usd=5000.0,
    ...     tranche_usd=160.0,
    ... )
    >>> if decision.action == SwingAction.BUY:
    ...     # Execute the trade
    ...     pass
    """

    def submit_buy_recommendation(
        self,
        confluence_result: ConfluenceResult,
        swing_state: SwingPolicyState,
        swing_config: SwingPolicyConfig,
        usdc_balance: float,
        equity_usd: float,
        tranche_usd: float,
    ) -> SwingDecision:
        """Check swing policy safety guards and return a buy decision.

        Validates the buy recommendation against all existing swing policy
        safety guards:
        1. Emergency stop — blocks all trades when triggered
        2. Daily trade limit — max_trades_per_day
        3. Shallow buy cooldown — shallow_cooldown_hours since last shallow buy
        4. Minimum trade size — min_trade_usd

        Parameters
        ----------
        confluence_result : ConfluenceResult
            The confluence evaluation result that triggered this recommendation.
        swing_state : SwingPolicyState
            Current swing policy state (tracks cooldowns, trade counts, etc.).
        swing_config : SwingPolicyConfig
            Swing policy configuration (thresholds, limits, etc.).
        usdc_balance : float
            Current USDC balance available for trading.
        equity_usd : float
            Current total equity in USD.
        tranche_usd : float
            The computed dollar amount to buy (from BottomDetector.compute_tranche_size).

        Returns
        -------
        SwingDecision
            A decision with action=BUY if all guards pass, or action=HOLD
            with a reason explaining why the trade was rejected.
        """
        now_ts = confluence_result.timestamp or int(time.time())

        meta = {
            "source": "bottom_detector",
            "confluence_score": confluence_result.score,
            "signal_strengths": confluence_result.signal_strengths,
            "is_shallow": True,
            "ts": now_ts,
        }

        # ── Guard 1: Emergency stop ──────────────────────────────────
        if swing_state.emergency_stopped:
            return SwingDecision(
                action=SwingAction.HOLD,
                reason=f"emergency_stop: {swing_state.emergency_reason}",
                meta={**meta, "emergency_stopped": True, "rejected_by": "emergency_stop"},
            )

        # ── Guard 2: Daily trade limit ───────────────────────────────
        if swing_state.trades_today(now_ts) >= swing_config.max_trades_per_day:
            return SwingDecision(
                action=SwingAction.HOLD,
                reason=f"max_trades_per_day reached ({swing_config.max_trades_per_day})",
                meta={**meta, "rejected_by": "daily_limit"},
            )

        # ── Guard 3: Shallow buy cooldown ────────────────────────────
        hours_since_last = _hours_since(now_ts, swing_state.last_shallow_buy_ts)
        if hours_since_last < swing_config.shallow_cooldown_hours:
            return SwingDecision(
                action=SwingAction.HOLD,
                reason=(
                    f"shallow_cooldown: {hours_since_last:.1f}h < "
                    f"{swing_config.shallow_cooldown_hours:.1f}h required"
                ),
                meta={**meta, "rejected_by": "cooldown", "hours_since_last": hours_since_last},
            )

        # ── Guard 4: Minimum trade size ──────────────────────────────
        if tranche_usd < swing_config.min_trade_usd:
            return SwingDecision(
                action=SwingAction.HOLD,
                reason=(
                    f"below_min_trade: ${tranche_usd:.2f} < "
                    f"${swing_config.min_trade_usd:.2f} minimum"
                ),
                meta={**meta, "rejected_by": "min_trade_size", "tranche_usd": tranche_usd},
            )

        # ── Guard 5: Sufficient USDC balance ─────────────────────────
        if usdc_balance < swing_config.min_trade_usd:
            return SwingDecision(
                action=SwingAction.HOLD,
                reason=(
                    f"insufficient_balance: ${usdc_balance:.2f} < "
                    f"${swing_config.min_trade_usd:.2f} minimum"
                ),
                meta={**meta, "rejected_by": "insufficient_balance"},
            )

        # ── All guards passed — emit BUY ─────────────────────────────
        return SwingDecision(
            action=SwingAction.BUY,
            reason=(
                f"bottom_detector_buy: confluence={confluence_result.score:.3f} "
                f"tranche=${tranche_usd:.2f}"
            ),
            usdc_amount=tranche_usd,
            meta=meta,
        )
