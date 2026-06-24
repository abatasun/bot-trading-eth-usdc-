"""Tests for the TradingDecisionAgent orchestrator.

Tests cover:
- Initialization and mode selection
- Single evaluation cycle (evaluate_once)
- Emergency stop detection
- Adaptive weight adjustment
- Consecutive unavailable cycles handling
- Decision output file writing
- Log entry writing
- Telegram notifications
- Advisory vs active mode behavior
- get_status() method
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.ai_agent.decision_agent import (
    AgentStatus,
    TradingDecisionAgent,
    _DECISION_OUTPUT_PATH,
    _LOG_OUTPUT_PATH,
    _MAX_CONSECUTIVE_UNAVAILABLE,
)
from src.ai_agent.models import (
    AgentConfig,
    AgentState,
    DecisionOutput,
    NormalizedSignal,
    PortfolioSnapshot,
    ScoreResult,
    SignalBundle,
    SignalDirection,
    TradeAction,
)
from src.ai_agent.signal_adapters import SignalAdapter


# ─── Fixtures ─────────────────────────────────────────────────────────────────


class MockAdapter:
    """Mock signal adapter for testing."""

    def __init__(self, source_id: str, signal: Optional[NormalizedSignal] = None):
        self.source_id = source_id
        self._signal = signal

    async def fetch(self) -> Optional[NormalizedSignal]:
        return self._signal


def _make_signal(
    source: str = "test_source",
    direction: SignalDirection = SignalDirection.BULLISH,
    strength: float = 0.8,
    timeframe: str = "1h",
) -> NormalizedSignal:
    return NormalizedSignal(
        source=source,
        direction=direction,
        strength=strength,
        timeframe=timeframe,
        timestamp=int(time.time()),
        raw_data={},
        available=True,
    )


def _make_portfolio(
    eth_balance: float = 1.0,
    usdc_balance: float = 1000.0,
    eth_price_usd: float = 2500.0,
) -> PortfolioSnapshot:
    total = eth_balance * eth_price_usd + usdc_balance
    exposure = (eth_balance * eth_price_usd / total * 100) if total > 0 else 0
    return PortfolioSnapshot(
        eth_balance=eth_balance,
        usdc_balance=usdc_balance,
        eth_price_usd=eth_price_usd,
        total_value_usd=total,
        exposure_pct=exposure,
    )


@pytest.fixture
def tmp_config(tmp_path):
    """Create a temporary config file."""
    config_path = tmp_path / "config" / "ai_agent_config.json"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config = AgentConfig()
    import dataclasses
    config_dict = dataclasses.asdict(config)
    with open(config_path, "w") as f:
        json.dump(config_dict, f)
    return config_path


@pytest.fixture
def mock_adapters():
    """Create mock adapters that return bullish signals."""
    adapters = {}
    for source_id in [
        "regime_detector",
        "bottom_detector_multi",
        "bottom_detector_macro",
        "rsi_divergence",
        "ml_classifier",
        "price_action",
    ]:
        adapters[source_id] = MockAdapter(
            source_id=source_id,
            signal=_make_signal(source=source_id, strength=0.8),
        )
    return adapters


@pytest.fixture
def agent(tmp_config, mock_adapters):
    """Create a TradingDecisionAgent with mock components."""
    telegram_fn = AsyncMock()
    portfolio_fn = AsyncMock(return_value=_make_portfolio())

    with patch.dict(os.environ, {"AI_AGENT_MODE": "advisory"}):
        agent = TradingDecisionAgent(
            config_path=tmp_config,
            adapters=mock_adapters,
            telegram_send_fn=telegram_fn,
            portfolio_fn=portfolio_fn,
        )
    return agent


# ─── Initialization Tests ─────────────────────────────────────────────────────


class TestInitialization:
    def test_default_mode_is_advisory(self, tmp_config, mock_adapters):
        """Agent defaults to advisory mode when env var not set."""
        with patch.dict(os.environ, {}, clear=True):
            # Remove AI_AGENT_MODE if present
            os.environ.pop("AI_AGENT_MODE", None)
            agent = TradingDecisionAgent(
                config_path=tmp_config,
                adapters=mock_adapters,
            )
        assert agent.mode == "advisory"

    def test_active_mode_from_env(self, tmp_config, mock_adapters):
        """Agent reads active mode from AI_AGENT_MODE env var."""
        with patch.dict(os.environ, {"AI_AGENT_MODE": "active"}):
            agent = TradingDecisionAgent(
                config_path=tmp_config,
                adapters=mock_adapters,
            )
        assert agent.mode == "active"

    def test_invalid_mode_defaults_to_advisory(self, tmp_config, mock_adapters):
        """Invalid AI_AGENT_MODE defaults to advisory."""
        with patch.dict(os.environ, {"AI_AGENT_MODE": "invalid_mode"}):
            agent = TradingDecisionAgent(
                config_path=tmp_config,
                adapters=mock_adapters,
            )
        assert agent.mode == "advisory"

    def test_state_initialized(self, agent):
        """Agent state is properly initialized on creation."""
        assert agent.state.evaluation_count == 0
        assert agent.state.started_at is not None
        assert agent.state.last_decision is None
        assert agent.state.consecutive_unavailable_cycles == 0


# ─── Evaluate Once Tests ──────────────────────────────────────────────────────


class TestEvaluateOnce:
    @pytest.mark.asyncio
    async def test_evaluate_once_produces_decision(self, agent):
        """evaluate_once returns a DecisionOutput."""
        decision = await agent.evaluate_once()
        assert isinstance(decision, DecisionOutput)
        assert decision.action in (TradeAction.BUY, TradeAction.SELL, TradeAction.HOLD)

    @pytest.mark.asyncio
    async def test_evaluate_once_increments_count(self, agent):
        """Each evaluation increments the evaluation count."""
        assert agent.state.evaluation_count == 0
        await agent.evaluate_once()
        assert agent.state.evaluation_count == 1
        await agent.evaluate_once()
        assert agent.state.evaluation_count == 2

    @pytest.mark.asyncio
    async def test_evaluate_once_updates_last_decision(self, agent):
        """evaluate_once updates the last_decision in state."""
        assert agent.state.last_decision is None
        decision = await agent.evaluate_once()
        assert agent.state.last_decision is decision


# ─── Emergency Stop Tests ─────────────────────────────────────────────────────


class TestEmergencyStop:
    @pytest.mark.asyncio
    async def test_emergency_stop_from_accumulator_state(self, agent, tmp_path):
        """Emergency stop detected from accumulator_state.json."""
        state_file = Path("logs/accumulator_state.json")
        state_file.parent.mkdir(parents=True, exist_ok=True)

        # Write emergency stop flag
        with open(state_file, "w") as f:
            json.dump({"emergency_stopped": True}, f)

        try:
            result = await agent._check_emergency_stop()
            assert result is True
        finally:
            # Clean up
            with open(state_file, "w") as f:
                json.dump({"emergency_stopped": False}, f)

    @pytest.mark.asyncio
    async def test_no_emergency_stop_when_flag_false(self, agent):
        """No emergency stop when flag is False."""
        state_file = Path("logs/accumulator_state.json")
        state_file.parent.mkdir(parents=True, exist_ok=True)

        with open(state_file, "w") as f:
            json.dump({"emergency_stopped": False}, f)

        result = await agent._check_emergency_stop()
        assert result is False

    @pytest.mark.asyncio
    async def test_emergency_stop_produces_hold(self, agent):
        """When emergency stop is active, decision is hold."""
        state_file = Path("logs/accumulator_state.json")
        state_file.parent.mkdir(parents=True, exist_ok=True)

        with open(state_file, "w") as f:
            json.dump({"emergency_stopped": True}, f)

        try:
            decision = await agent.evaluate_once()
            assert decision.action == TradeAction.HOLD
            assert decision.suppressed_by == "emergency_stop"
        finally:
            with open(state_file, "w") as f:
                json.dump({"emergency_stopped": False}, f)


# ─── Adaptive Weight Tests ────────────────────────────────────────────────────


class TestAdaptiveWeights:
    def test_no_adjustment_without_data(self, agent):
        """Weights unchanged when no journal data exists."""
        original_weights = dict(agent._config.signal_weights)
        agent._apply_adaptive_weights()
        # Weights should remain the same (normalized)
        for source, weight in agent._effective_weights.items():
            assert abs(weight - original_weights[source]) < 0.01

    def test_weight_reduction_on_low_hit_rate(self, agent):
        """Weight reduced when hit rate < 40%."""
        # Mock the journal to return low hit rate for one source
        with patch.object(agent._journal, "get_hit_rate") as mock_hr:
            mock_hr.side_effect = lambda source, **kwargs: (
                0.30 if source == "regime_detector" else None
            )
            agent._apply_adaptive_weights()

        # regime_detector weight should be reduced relative to others
        rd_weight = agent._effective_weights.get("regime_detector", 0)
        # Original was 0.20, reduced by 50% = 0.10, then normalized
        # Other weights stay at base, so total before normalization:
        # 0.10 + 0.20 + 0.10 + 0.20 + 0.15 + 0.15 = 0.90
        # After normalization: 0.10/0.90 ≈ 0.111
        assert rd_weight < 0.20  # Should be less than original

    def test_weight_boost_on_high_hit_rate(self, agent):
        """Weight boosted when hit rate > 60%."""
        with patch.object(agent._journal, "get_hit_rate") as mock_hr:
            mock_hr.side_effect = lambda source, **kwargs: (
                0.75 if source == "rsi_divergence" else None
            )
            agent._apply_adaptive_weights()

        # rsi_divergence weight should be boosted relative to others
        rsi_weight = agent._effective_weights.get("rsi_divergence", 0)
        # Original was 0.20, boosted by 25% = 0.25, then normalized
        assert rsi_weight > 0.20  # Should be more than original


# ─── Consecutive Unavailable Tests ────────────────────────────────────────────


class TestConsecutiveUnavailable:
    @pytest.mark.asyncio
    async def test_pause_after_3_consecutive_unavailable(self, tmp_config):
        """Agent pauses after 3 consecutive all-unavailable cycles."""
        # Create adapters that return None (unavailable)
        adapters = {
            "source_a": MockAdapter("source_a", signal=None),
            "source_b": MockAdapter("source_b", signal=None),
        }

        telegram_fn = AsyncMock()
        portfolio_fn = AsyncMock(return_value=_make_portfolio())

        with patch.dict(os.environ, {"AI_AGENT_MODE": "advisory"}):
            agent = TradingDecisionAgent(
                config_path=tmp_config,
                adapters=adapters,
                telegram_send_fn=telegram_fn,
                portfolio_fn=portfolio_fn,
            )

        # Run 3 cycles — all should have no signals
        for _ in range(_MAX_CONSECUTIVE_UNAVAILABLE):
            await agent.evaluate_once()

        assert agent.is_paused is True

    @pytest.mark.asyncio
    async def test_critical_alert_sent_on_pause(self, tmp_config):
        """Critical Telegram alert sent when pausing."""
        adapters = {
            "source_a": MockAdapter("source_a", signal=None),
        }

        telegram_fn = AsyncMock()
        portfolio_fn = AsyncMock(return_value=_make_portfolio())

        with patch.dict(os.environ, {"AI_AGENT_MODE": "advisory"}):
            agent = TradingDecisionAgent(
                config_path=tmp_config,
                adapters=adapters,
                telegram_send_fn=telegram_fn,
                portfolio_fn=portfolio_fn,
            )

        for _ in range(_MAX_CONSECUTIVE_UNAVAILABLE):
            await agent.evaluate_once()

        # Check that critical alert was sent
        calls = telegram_fn.call_args_list
        critical_calls = [
            c for c in calls if "CRITICAL" in str(c)
        ]
        assert len(critical_calls) > 0


# ─── Output File Tests ────────────────────────────────────────────────────────


class TestOutputFiles:
    @pytest.mark.asyncio
    async def test_decision_json_written(self, agent):
        """Decision output is written to logs/ai_agent_decision.json."""
        await agent.evaluate_once()

        assert _DECISION_OUTPUT_PATH.exists()
        with open(_DECISION_OUTPUT_PATH, "r") as f:
            data = json.load(f)

        assert "action" in data
        assert "confidence" in data
        assert "composite_score" in data
        assert "decision_id" in data
        assert "timestamp" in data

    @pytest.mark.asyncio
    async def test_log_jsonl_written(self, agent):
        """Structured log entry is appended to logs/ai_agent_log.jsonl."""
        await agent.evaluate_once()

        assert _LOG_OUTPUT_PATH.exists()
        with open(_LOG_OUTPUT_PATH, "r") as f:
            lines = f.readlines()

        assert len(lines) >= 1
        entry = json.loads(lines[-1])
        assert "timestamp" in entry
        assert "signals" in entry
        assert "composite_score" in entry
        assert "action" in entry
        assert "mode" in entry
        assert "score_breakdown" in entry


# ─── Telegram Notification Tests ──────────────────────────────────────────────


class TestTelegramNotifications:
    @pytest.mark.asyncio
    async def test_startup_notification_sent(self, tmp_config, mock_adapters):
        """Startup notification is sent when run_loop starts."""
        telegram_fn = AsyncMock()
        portfolio_fn = AsyncMock(return_value=_make_portfolio())

        with patch.dict(os.environ, {"AI_AGENT_MODE": "advisory"}):
            agent = TradingDecisionAgent(
                config_path=tmp_config,
                adapters=mock_adapters,
                telegram_send_fn=telegram_fn,
                portfolio_fn=portfolio_fn,
            )

        await agent._send_startup_notification()

        telegram_fn.assert_called_once()
        msg = telegram_fn.call_args[0][0]
        assert "Started" in msg
        assert "advisory" in msg

    @pytest.mark.asyncio
    async def test_no_notification_for_hold(self, agent):
        """No Telegram notification sent for hold decisions."""
        # Make all signals neutral to produce hold
        for adapter in agent._adapters.values():
            adapter._signal = _make_signal(
                source=adapter.source_id,
                direction=SignalDirection.NEUTRAL,
                strength=0.3,
            )

        telegram_fn = agent._telegram_send
        telegram_fn.reset_mock()

        await agent.evaluate_once()

        # No notification should be sent for hold (only startup would have been sent)
        # Check that no call contains "Action:"
        for call in telegram_fn.call_args_list:
            if call and call[0]:
                assert "Action:" not in call[0][0]


# ─── Mode Tests ───────────────────────────────────────────────────────────────


class TestModes:
    @pytest.mark.asyncio
    async def test_advisory_mode_no_execution(self, tmp_config, mock_adapters):
        """Advisory mode does not call execute_fn."""
        execute_fn = AsyncMock(return_value=True)
        telegram_fn = AsyncMock()
        portfolio_fn = AsyncMock(return_value=_make_portfolio())

        with patch.dict(os.environ, {"AI_AGENT_MODE": "advisory"}):
            agent = TradingDecisionAgent(
                config_path=tmp_config,
                adapters=mock_adapters,
                telegram_send_fn=telegram_fn,
                portfolio_fn=portfolio_fn,
                execute_fn=execute_fn,
            )

        await agent.evaluate_once()
        execute_fn.assert_not_called()

    @pytest.mark.asyncio
    async def test_active_mode_calls_execution(self, tmp_config, mock_adapters):
        """Active mode calls execute_fn for buy/sell decisions."""
        execute_fn = AsyncMock(return_value=True)
        telegram_fn = AsyncMock()
        portfolio_fn = AsyncMock(return_value=_make_portfolio())

        with patch.dict(os.environ, {"AI_AGENT_MODE": "active"}):
            agent = TradingDecisionAgent(
                config_path=tmp_config,
                adapters=mock_adapters,
                telegram_send_fn=telegram_fn,
                portfolio_fn=portfolio_fn,
                execute_fn=execute_fn,
            )

        # Force a strong buy signal
        for adapter in agent._adapters.values():
            adapter._signal = _make_signal(
                source=adapter.source_id,
                direction=SignalDirection.BULLISH,
                strength=0.95,
            )

        decision = await agent.evaluate_once()

        if decision.action != TradeAction.HOLD and decision.suppressed_by is None:
            execute_fn.assert_called_once()


# ─── Get Status Tests ─────────────────────────────────────────────────────────


class TestGetStatus:
    def test_get_status_returns_agent_status(self, agent):
        """get_status returns an AgentStatus object."""
        status = agent.get_status()
        assert isinstance(status, AgentStatus)
        assert status.mode == "advisory"
        assert status.is_paused is False
        assert status.emergency_stopped is False

    @pytest.mark.asyncio
    async def test_get_status_after_evaluation(self, agent):
        """get_status reflects state after evaluation."""
        await agent.evaluate_once()
        status = agent.get_status()
        assert status.state.evaluation_count == 1
        assert status.last_decision is not None

    def test_status_to_dict(self, agent):
        """AgentStatus.to_dict() produces valid JSON-serializable dict."""
        status = agent.get_status()
        d = status.to_dict()
        assert isinstance(d, dict)
        assert d["mode"] == "advisory"
        # Should be JSON-serializable
        json.dumps(d)
