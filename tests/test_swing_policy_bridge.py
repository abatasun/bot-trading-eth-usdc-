"""Tests for SwingPolicyBridge — bottom detector integration with swing policy.

Validates that the bridge correctly delegates safety guard enforcement to the
existing swing policy (emergency stop, cooldown, daily limit, min trade size).
"""

from __future__ import annotations

import time

from src.accumulator_swing.policy import (
    SwingAction,
    SwingPolicyConfig,
    SwingPolicyState,
)
from src.bottom_detector.integration import SwingPolicyBridge
from src.bottom_detector.models import ConfluenceResult


def _make_confluence_result(score: float = 0.75, ts: int = 0) -> ConfluenceResult:
    """Create a test ConfluenceResult."""
    if ts == 0:
        ts = int(time.time())
    return ConfluenceResult(
        score=score,
        status="ok",
        signal_strengths={"volume": 0.8, "mtf_rsi": 0.6, "funding_rate": 0.7, "exchange_flow": 0.5},
        signal_available={"volume": True, "mtf_rsi": True, "funding_rate": True, "exchange_flow": True},
        effective_weights={"volume": 0.25, "mtf_rsi": 0.35, "funding_rate": 0.20, "exchange_flow": 0.20},
        excluded_signals=[],
        timestamp=ts,
    )


def _make_swing_state(**kwargs) -> SwingPolicyState:
    """Create a test SwingPolicyState with optional overrides."""
    return SwingPolicyState(**kwargs)


def _make_swing_config(**kwargs) -> SwingPolicyConfig:
    """Create a test SwingPolicyConfig with optional overrides."""
    return SwingPolicyConfig(**kwargs)


class TestSwingPolicyBridgeAccept:
    """Tests where all guards pass and the buy is accepted."""

    def test_buy_accepted_when_all_guards_pass(self):
        bridge = SwingPolicyBridge()
        result = _make_confluence_result(score=0.80)
        state = _make_swing_state()
        config = _make_swing_config()

        decision = bridge.submit_buy_recommendation(
            confluence_result=result,
            swing_state=state,
            swing_config=config,
            usdc_balance=1000.0,
            equity_usd=5000.0,
            tranche_usd=160.0,
        )

        assert decision.action == SwingAction.BUY
        assert decision.usdc_amount == 160.0
        assert "bottom_detector_buy" in decision.reason
        assert decision.meta["source"] == "bottom_detector"
        assert decision.meta["is_shallow"] is True

    def test_buy_meta_contains_confluence_score(self):
        bridge = SwingPolicyBridge()
        result = _make_confluence_result(score=0.72)
        state = _make_swing_state()
        config = _make_swing_config()

        decision = bridge.submit_buy_recommendation(
            confluence_result=result,
            swing_state=state,
            swing_config=config,
            usdc_balance=1000.0,
            equity_usd=5000.0,
            tranche_usd=144.0,
        )

        assert decision.action == SwingAction.BUY
        assert decision.meta["confluence_score"] == 0.72


class TestSwingPolicyBridgeEmergencyStop:
    """Tests for emergency stop guard."""

    def test_rejected_when_emergency_stopped(self):
        bridge = SwingPolicyBridge()
        result = _make_confluence_result(score=1.0)
        state = _make_swing_state(emergency_stopped=True, emergency_reason="drawdown 30%")
        config = _make_swing_config()

        decision = bridge.submit_buy_recommendation(
            confluence_result=result,
            swing_state=state,
            swing_config=config,
            usdc_balance=10000.0,
            equity_usd=50000.0,
            tranche_usd=2000.0,
        )

        assert decision.action == SwingAction.HOLD
        assert "emergency_stop" in decision.reason
        assert decision.meta["rejected_by"] == "emergency_stop"


class TestSwingPolicyBridgeDailyLimit:
    """Tests for daily trade limit guard."""

    def test_rejected_when_daily_limit_reached(self):
        bridge = SwingPolicyBridge()
        now_ts = int(time.time())
        result = _make_confluence_result(score=0.80, ts=now_ts)
        state = _make_swing_state()
        config = _make_swing_config(max_trades_per_day=4)

        # Register 4 trades today
        for _ in range(4):
            state.register_trade(now_ts)

        decision = bridge.submit_buy_recommendation(
            confluence_result=result,
            swing_state=state,
            swing_config=config,
            usdc_balance=1000.0,
            equity_usd=5000.0,
            tranche_usd=160.0,
        )

        assert decision.action == SwingAction.HOLD
        assert "max_trades_per_day" in decision.reason
        assert decision.meta["rejected_by"] == "daily_limit"


class TestSwingPolicyBridgeCooldown:
    """Tests for shallow buy cooldown guard."""

    def test_rejected_when_cooldown_not_elapsed(self):
        bridge = SwingPolicyBridge()
        now_ts = int(time.time())
        # Last shallow buy was 1 hour ago (cooldown is 18h by default)
        last_shallow_ts = now_ts - 3600
        result = _make_confluence_result(score=0.80, ts=now_ts)
        state = _make_swing_state(last_shallow_buy_ts=last_shallow_ts)
        config = _make_swing_config(shallow_cooldown_hours=18.0)

        decision = bridge.submit_buy_recommendation(
            confluence_result=result,
            swing_state=state,
            swing_config=config,
            usdc_balance=1000.0,
            equity_usd=5000.0,
            tranche_usd=160.0,
        )

        assert decision.action == SwingAction.HOLD
        assert "shallow_cooldown" in decision.reason
        assert decision.meta["rejected_by"] == "cooldown"

    def test_accepted_when_cooldown_elapsed(self):
        bridge = SwingPolicyBridge()
        now_ts = int(time.time())
        # Last shallow buy was 20 hours ago (cooldown is 18h)
        last_shallow_ts = now_ts - 20 * 3600
        result = _make_confluence_result(score=0.80, ts=now_ts)
        state = _make_swing_state(last_shallow_buy_ts=last_shallow_ts)
        config = _make_swing_config(shallow_cooldown_hours=18.0)

        decision = bridge.submit_buy_recommendation(
            confluence_result=result,
            swing_state=state,
            swing_config=config,
            usdc_balance=1000.0,
            equity_usd=5000.0,
            tranche_usd=160.0,
        )

        assert decision.action == SwingAction.BUY


class TestSwingPolicyBridgeMinTrade:
    """Tests for minimum trade size guard."""

    def test_rejected_when_below_min_trade(self):
        bridge = SwingPolicyBridge()
        result = _make_confluence_result(score=0.80)
        state = _make_swing_state()
        config = _make_swing_config(min_trade_usd=50.0)

        decision = bridge.submit_buy_recommendation(
            confluence_result=result,
            swing_state=state,
            swing_config=config,
            usdc_balance=1000.0,
            equity_usd=5000.0,
            tranche_usd=30.0,  # Below min_trade_usd of 50
        )

        assert decision.action == SwingAction.HOLD
        assert "below_min_trade" in decision.reason
        assert decision.meta["rejected_by"] == "min_trade_size"

    def test_rejected_when_insufficient_balance(self):
        bridge = SwingPolicyBridge()
        result = _make_confluence_result(score=0.80)
        state = _make_swing_state()
        config = _make_swing_config(min_trade_usd=50.0)

        decision = bridge.submit_buy_recommendation(
            confluence_result=result,
            swing_state=state,
            swing_config=config,
            usdc_balance=30.0,  # Below min_trade_usd
            equity_usd=5000.0,
            tranche_usd=160.0,
        )

        assert decision.action == SwingAction.HOLD
        assert "insufficient_balance" in decision.reason
        assert decision.meta["rejected_by"] == "insufficient_balance"


class TestSwingPolicyBridgeGuardPriority:
    """Tests that guards are checked in the correct priority order."""

    def test_emergency_stop_takes_priority_over_all(self):
        """Emergency stop should reject even if other guards would also reject."""
        bridge = SwingPolicyBridge()
        now_ts = int(time.time())
        result = _make_confluence_result(score=0.80, ts=now_ts)
        state = _make_swing_state(
            emergency_stopped=True,
            emergency_reason="drawdown",
            last_shallow_buy_ts=now_ts - 60,  # Also in cooldown
        )
        config = _make_swing_config()

        # Register max trades too
        for _ in range(4):
            state.register_trade(now_ts)

        decision = bridge.submit_buy_recommendation(
            confluence_result=result,
            swing_state=state,
            swing_config=config,
            usdc_balance=1000.0,
            equity_usd=5000.0,
            tranche_usd=160.0,
        )

        # Emergency stop should be the reason, not daily limit or cooldown
        assert decision.action == SwingAction.HOLD
        assert "emergency_stop" in decision.reason
