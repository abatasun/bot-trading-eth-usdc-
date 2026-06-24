"""Unit tests for AccumulatorAgent class.

Tests the core behavior:
- AgentProcess protocol conformance (agent_id, start, stop, heartbeat)
- Signal handling with risk confirmation
- 5-second timeout for risk confirmation (Requirement 3.7)
- Signal discarding on timeout
- Halt behavior
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.mcp_agent.accumulator_agent import (
    AccumulatorAgent,
    AccumulatorConfig,
    AccumulatorState,
)
from src.mcp_agent.models import RiskDecision, SignalPayload, TransactionResult


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def config() -> AccumulatorConfig:
    """Create a test config with short timeout for faster tests."""
    return AccumulatorConfig(
        agent_id="test_accumulator",
        risk_confirmation_timeout=0.5,  # Short timeout for tests
        mode="both",
    )


@pytest.fixture
def mock_risk_manager() -> AsyncMock:
    """Create a mock RiskManagerAgent."""
    rm = AsyncMock()
    rm.confirm_trade = AsyncMock(
        return_value=RiskDecision(
            approved=True,
            reason="All risk checks passed",
            timestamp=1000000,
            signal_ref="test:1000",
            decision_type="allocation",
        )
    )
    return rm


@pytest.fixture
def mock_wallet() -> AsyncMock:
    """Create a mock AgenticWallet."""
    wallet = AsyncMock()
    wallet.submit_transaction = AsyncMock(
        return_value=TransactionResult(
            tx_hash="0xabc123",
            gas_used=21000,
            status="success",
            amount_out=1.5,
            error="",
        )
    )
    return wallet


@pytest.fixture
def agent(
    config: AccumulatorConfig,
    mock_risk_manager: AsyncMock,
    mock_wallet: AsyncMock,
) -> AccumulatorAgent:
    """Create an AccumulatorAgent with mocked dependencies."""
    return AccumulatorAgent(
        config=config,
        risk_manager=mock_risk_manager,
        wallet=mock_wallet,
    )


@pytest.fixture
def buy_signal() -> SignalPayload:
    """Create a sample buy signal."""
    return SignalPayload(
        action="buy",
        confidence=0.85,
        source_agent="bottom_detector",
        timestamp=1700000000000,
        asset_pair="ETH/USDC",
        timeframe="1h",
        indicators={"rsi": 28.5, "atr_spike": 2.1},
    )


@pytest.fixture
def sell_signal() -> SignalPayload:
    """Create a sample sell signal."""
    return SignalPayload(
        action="sell",
        confidence=0.9,
        source_agent="bottom_detector",
        timestamp=1700000000000,
        asset_pair="ETH/USDC",
        timeframe="1h",
        indicators={"rsi": 78.0},
    )


@pytest.fixture
def hold_signal() -> SignalPayload:
    """Create a sample hold signal."""
    return SignalPayload(
        action="hold",
        confidence=0.5,
        source_agent="coordinator",
        timestamp=1700000000000,
        asset_pair="ETH/USDC",
        timeframe="1h",
        indicators={},
    )


@pytest.fixture
def halt_signal() -> SignalPayload:
    """Create a halt signal from coordinator."""
    return SignalPayload(
        action="hold",
        confidence=1.0,
        source_agent="coordinator",
        timestamp=1700000000000,
        asset_pair="ALL",
        timeframe="1m",
        indicators={"halt": 1.0},
    )


# ---------------------------------------------------------------------------
# AgentProcess protocol tests
# ---------------------------------------------------------------------------


class TestAgentProcessProtocol:
    """Tests for AgentProcess protocol conformance."""

    def test_agent_id_property(self, agent: AccumulatorAgent) -> None:
        assert agent.agent_id == "test_accumulator"

    @pytest.mark.asyncio
    async def test_start_sets_running(self, agent: AccumulatorAgent) -> None:
        await agent.start()
        assert agent._running is True

    @pytest.mark.asyncio
    async def test_stop_clears_running(self, agent: AccumulatorAgent) -> None:
        await agent.start()
        await agent.stop()
        assert agent._running is False

    @pytest.mark.asyncio
    async def test_heartbeat_returns_status(self, agent: AccumulatorAgent) -> None:
        await agent.start()
        result = await agent.heartbeat()

        assert result["agent_id"] == "test_accumulator"
        assert result["status"] == "running"
        assert result["timestamp"] > 0
        assert result["uptime_seconds"] >= 0
        assert result["halted"] is False

    @pytest.mark.asyncio
    async def test_heartbeat_when_stopped(self, agent: AccumulatorAgent) -> None:
        result = await agent.heartbeat()
        assert result["status"] == "stopped"


# ---------------------------------------------------------------------------
# Signal handling tests
# ---------------------------------------------------------------------------


class TestSignalHandling:
    """Tests for handle_signal() method."""

    @pytest.mark.asyncio
    async def test_buy_signal_with_risk_approval(
        self,
        agent: AccumulatorAgent,
        buy_signal: SignalPayload,
        mock_risk_manager: AsyncMock,
    ) -> None:
        """Buy signal approved by risk manager should execute trade."""
        await agent.start()
        result = await agent.handle_signal(buy_signal)

        mock_risk_manager.confirm_trade.assert_called_once_with(buy_signal)
        assert result is not None
        assert result.status == "success"
        assert agent._signals_executed == 1

    @pytest.mark.asyncio
    async def test_sell_signal_with_risk_approval(
        self,
        agent: AccumulatorAgent,
        sell_signal: SignalPayload,
        mock_risk_manager: AsyncMock,
    ) -> None:
        """Sell signal approved by risk manager should execute trade."""
        await agent.start()
        result = await agent.handle_signal(sell_signal)

        mock_risk_manager.confirm_trade.assert_called_once_with(sell_signal)
        assert result is not None
        assert result.status == "success"

    @pytest.mark.asyncio
    async def test_hold_signal_not_acted_upon(
        self,
        agent: AccumulatorAgent,
        hold_signal: SignalPayload,
        mock_risk_manager: AsyncMock,
    ) -> None:
        """Hold signals should be acknowledged but not trigger risk check."""
        await agent.start()
        result = await agent.handle_signal(hold_signal)

        assert result is None
        mock_risk_manager.confirm_trade.assert_not_called()
        assert agent._signals_received == 1
        assert agent._signals_executed == 0

    @pytest.mark.asyncio
    async def test_risk_rejection_discards_signal(
        self,
        agent: AccumulatorAgent,
        buy_signal: SignalPayload,
        mock_risk_manager: AsyncMock,
    ) -> None:
        """Signal rejected by risk manager should not execute trade."""
        mock_risk_manager.confirm_trade.return_value = RiskDecision(
            approved=False,
            reason="Daily loss limit breached",
            timestamp=1000000,
            signal_ref="test:1000",
            decision_type="daily_loss",
        )

        await agent.start()
        result = await agent.handle_signal(buy_signal)

        assert result is None
        assert agent._signals_rejected_risk == 1
        assert agent._signals_executed == 0


# ---------------------------------------------------------------------------
# Timeout tests (Requirement 3.7)
# ---------------------------------------------------------------------------


class TestRiskConfirmationTimeout:
    """Tests for 5-second risk confirmation timeout (Requirement 3.7)."""

    @pytest.mark.asyncio
    async def test_timeout_discards_signal(
        self,
        agent: AccumulatorAgent,
        buy_signal: SignalPayload,
        mock_risk_manager: AsyncMock,
    ) -> None:
        """Signal should be discarded if risk confirmation times out."""

        async def slow_confirm(*args, **kwargs):
            await asyncio.sleep(2.0)  # Exceeds 0.5s test timeout
            return RiskDecision(
                approved=True,
                reason="Too late",
                timestamp=1000000,
                signal_ref="test:1000",
                decision_type="allocation",
            )

        mock_risk_manager.confirm_trade = slow_confirm

        await agent.start()
        result = await agent.handle_signal(buy_signal)

        assert result is None
        assert agent._signals_discarded_timeout == 1
        assert agent._signals_executed == 0

    @pytest.mark.asyncio
    async def test_fast_confirmation_succeeds(
        self,
        agent: AccumulatorAgent,
        buy_signal: SignalPayload,
        mock_risk_manager: AsyncMock,
    ) -> None:
        """Signal should execute if risk confirmation is within timeout."""

        async def fast_confirm(*args, **kwargs):
            await asyncio.sleep(0.01)  # Well within 0.5s timeout
            return RiskDecision(
                approved=True,
                reason="All checks passed",
                timestamp=1000000,
                signal_ref="test:1000",
                decision_type="allocation",
            )

        mock_risk_manager.confirm_trade = fast_confirm

        await agent.start()
        result = await agent.handle_signal(buy_signal)

        assert result is not None
        assert result.status == "success"
        assert agent._signals_executed == 1

    @pytest.mark.asyncio
    async def test_risk_manager_exception_discards_signal(
        self,
        agent: AccumulatorAgent,
        buy_signal: SignalPayload,
        mock_risk_manager: AsyncMock,
    ) -> None:
        """Signal should be discarded if risk manager raises an exception."""
        mock_risk_manager.confirm_trade.side_effect = RuntimeError("Connection lost")

        await agent.start()
        result = await agent.handle_signal(buy_signal)

        assert result is None
        assert agent._signals_discarded_timeout == 1


# ---------------------------------------------------------------------------
# Halt behavior tests
# ---------------------------------------------------------------------------


class TestHaltBehavior:
    """Tests for halt signal handling."""

    @pytest.mark.asyncio
    async def test_halt_signal_sets_halted(
        self,
        agent: AccumulatorAgent,
        halt_signal: SignalPayload,
    ) -> None:
        """Halt signal from coordinator should set agent to halted state."""
        await agent.start()
        await agent.handle_signal(halt_signal)

        assert agent._halted is True

    @pytest.mark.asyncio
    async def test_halted_agent_rejects_buy_signal(
        self,
        agent: AccumulatorAgent,
        buy_signal: SignalPayload,
        mock_risk_manager: AsyncMock,
    ) -> None:
        """Halted agent should reject buy/sell signals without risk check."""
        await agent.start()
        agent._halted = True

        result = await agent.handle_signal(buy_signal)

        assert result is None
        mock_risk_manager.confirm_trade.assert_not_called()

    @pytest.mark.asyncio
    async def test_set_halted_externally(self, agent: AccumulatorAgent) -> None:
        """External halt setting should work."""
        agent.set_halted(True)
        assert agent._halted is True

        agent.set_halted(False)
        assert agent._halted is False


# ---------------------------------------------------------------------------
# State access tests
# ---------------------------------------------------------------------------


class TestGetCurrentState:
    """Tests for get_current_state() method."""

    @pytest.mark.asyncio
    async def test_returns_accumulator_state(
        self, agent: AccumulatorAgent
    ) -> None:
        """get_current_state should return an AccumulatorState model."""
        await agent.start()
        state = await agent.get_current_state()

        assert isinstance(state, AccumulatorState)
        assert state.agent_id == "test_accumulator"
        assert state.is_running is True
        assert state.mode == "both"

    @pytest.mark.asyncio
    async def test_state_reflects_signal_counts(
        self,
        agent: AccumulatorAgent,
        buy_signal: SignalPayload,
    ) -> None:
        """State should reflect signal processing counts."""
        await agent.start()
        await agent.handle_signal(buy_signal)

        state = await agent.get_current_state()
        assert state.signals_received == 1
        assert state.signals_executed == 1

    @pytest.mark.asyncio
    async def test_state_reflects_timeout_count(
        self,
        agent: AccumulatorAgent,
        buy_signal: SignalPayload,
        mock_risk_manager: AsyncMock,
    ) -> None:
        """State should reflect timeout discards."""

        async def slow_confirm(*args, **kwargs):
            await asyncio.sleep(2.0)
            return RiskDecision(
                approved=True,
                reason="Too late",
                timestamp=1000000,
                signal_ref="test:1000",
                decision_type="allocation",
            )

        mock_risk_manager.confirm_trade = slow_confirm

        await agent.start()
        await agent.handle_signal(buy_signal)

        state = await agent.get_current_state()
        assert state.signals_discarded_timeout == 1


# ---------------------------------------------------------------------------
# No risk manager configured tests
# ---------------------------------------------------------------------------


class TestNoRiskManager:
    """Tests for behavior when no risk manager is configured."""

    @pytest.mark.asyncio
    async def test_discards_signal_without_risk_manager(
        self, buy_signal: SignalPayload
    ) -> None:
        """Without a risk manager, signals should be discarded."""
        agent = AccumulatorAgent(
            config=AccumulatorConfig(agent_id="no_rm"),
            risk_manager=None,
        )
        await agent.start()
        result = await agent.handle_signal(buy_signal)

        assert result is None
        assert agent._signals_discarded_timeout == 1
