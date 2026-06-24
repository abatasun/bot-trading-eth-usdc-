"""Integration tests for end-to-end signal flow.

Validates the full signal pipeline:
1. Signal from BottomDetector through Coordinator to Accumulator with risk confirmation
2. Halt broadcast stops all trading
3. MCP client calling tools through full stack (mock wallet/blockchain)

Uses actual classes: BottomDetectorAgent, AgentCoordinator, AccumulatorAgent,
RiskManagerAgent. Wired together as in main.py. Network calls (Binance, blockchain)
are mocked.

Feature: base-mcp-agent-integration

Validates: Requirements 3.2, 3.4, 3.7
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest

from src.mcp_agent.accumulator_agent import AccumulatorAgent, AccumulatorConfig
from src.mcp_agent.bottom_agent import BottomDetectorAgent, BottomAgentConfig
from src.mcp_agent.coordinator import AgentCoordinator, CoordinatorConfig
from src.mcp_agent.mcp_server import MCPServerApp
from src.mcp_agent.models import (
    RiskDecision,
    SignalPayload,
    SpendingPolicy,
    TransactionResult,
)
from src.mcp_agent.risk_agent import RiskConfig, RiskManagerAgent


# ---------------------------------------------------------------------------
# Fixtures — wire components together as in main.py
# ---------------------------------------------------------------------------


@pytest.fixture
def tmp_state_file(tmp_path: Path) -> Path:
    """Temporary state file for coordinator."""
    return tmp_path / "agent_coordinator_state.json"


@pytest.fixture
def tmp_audit_file(tmp_path: Path) -> Path:
    """Temporary audit trail file for risk manager."""
    return tmp_path / "risk_audit.jsonl"


@pytest.fixture
def risk_config(tmp_audit_file: Path) -> RiskConfig:
    """Risk manager config with relaxed limits for integration testing."""
    return RiskConfig(
        allocation_limits={
            "accumulator": 0.60,
            "bottom_detector": 0.30,
            "rsi_divergence": 0.10,
        },
        daily_loss_threshold=0.05,
        max_gas_usdc=5.0,
        frequency_anomaly_multiplier=3.0,
        min_eth_reserve=0.01,
        audit_trail_file=tmp_audit_file,
        telegram_bot_token="",
        telegram_chat_id="",
    )


@pytest.fixture
def risk_agent(risk_config: RiskConfig) -> RiskManagerAgent:
    """Real RiskManagerAgent with safe defaults for testing."""
    agent = RiskManagerAgent(config=risk_config)
    # Set portfolio state so risk checks pass
    agent.set_eth_balance(1.0)  # Well above 0.01 minimum
    agent.set_total_portfolio_value(10000.0)
    agent.set_portfolio_value_at_midnight(10000.0)
    agent.set_current_allocations({
        "accumulator": 1000.0,
        "bottom_detector": 500.0,
        "rsi_divergence": 100.0,
    })
    return agent


@pytest.fixture
def mock_wallet() -> AsyncMock:
    """Mock wallet that simulates successful transactions."""
    wallet = AsyncMock()
    wallet.submit_transaction = AsyncMock(
        return_value=TransactionResult(
            tx_hash="0xintegration_test_tx_hash",
            gas_used=21000,
            status="success",
            amount_out=1.5,
            error="",
        )
    )
    wallet.is_session_valid = True
    wallet.spending_policy = SpendingPolicy(
        max_per_transaction_usdc=500.0,
        max_daily_usdc=2000.0,
    )
    wallet.chain_id = 8453
    return wallet


@pytest.fixture
def accumulator_agent(
    risk_agent: RiskManagerAgent,
    mock_wallet: AsyncMock,
) -> AccumulatorAgent:
    """Real AccumulatorAgent wired to real RiskManager and mock wallet."""
    config = AccumulatorConfig(
        agent_id="accumulator",
        risk_confirmation_timeout=5.0,
        mode="both",
    )
    return AccumulatorAgent(
        config=config,
        risk_manager=risk_agent,
        wallet=mock_wallet,
    )


@pytest.fixture
def bottom_agent() -> BottomDetectorAgent:
    """Real BottomDetectorAgent (detection cycle will be mocked)."""
    config = BottomAgentConfig(
        cycle_interval=300.0,
        asset="ETH",
        asset_pair="ETH/USDC",
        enable_macro=False,  # Disable macro to avoid network calls
    )
    return BottomDetectorAgent(config=config)


@pytest.fixture
def coordinator(
    tmp_state_file: Path,
    bottom_agent: BottomDetectorAgent,
    accumulator_agent: AccumulatorAgent,
) -> AgentCoordinator:
    """Real AgentCoordinator wired with real agents as in main.py."""
    config = CoordinatorConfig(
        state_file=tmp_state_file,
        health_check_interval=10.0,
        heartbeat_timeout=30.0,
        signal_relay_deadline=0.5,
        conflict_window=2.0,
        telegram_bot_token="",
        telegram_chat_id="",
    )
    coord = AgentCoordinator(config=config)

    # Register agents
    coord.register_agent(bottom_agent)
    coord.register_agent(accumulator_agent)

    # Register signal handler: coordinator routes to accumulator
    coord.register_signal_handler("accumulator", accumulator_agent.handle_signal)

    # Wire bottom detector signal callback through coordinator
    async def _bottom_signal_callback(signal: Any, source: str) -> None:
        await coord.route_signal(signal, source, target="accumulator")

    bottom_agent.set_signal_callback(_bottom_signal_callback)

    return coord


@pytest.fixture
def buy_signal() -> SignalPayload:
    """A buy signal as would be produced by the bottom detector."""
    return SignalPayload(
        action="buy",
        confidence=0.85,
        source_agent="bottom_detector",
        timestamp=int(time.time() * 1000),
        asset_pair="ETH/USDC",
        timeframe="4h",
        indicators={"confluence_score": 0.85, "rsi": 28.0},
    )


# ---------------------------------------------------------------------------
# Test 1: Signal from BottomDetector → Coordinator → Accumulator with risk
# confirmation (Validates: Requirements 3.2, 3.7)
# ---------------------------------------------------------------------------


class TestEndToEndSignalFlow:
    """Integration test: full signal flow from BottomDetector to trade execution."""

    @pytest.mark.asyncio
    async def test_bottom_signal_flows_through_coordinator_to_accumulator(
        self,
        coordinator: AgentCoordinator,
        bottom_agent: BottomDetectorAgent,
        accumulator_agent: AccumulatorAgent,
        risk_agent: RiskManagerAgent,
        mock_wallet: AsyncMock,
        buy_signal: SignalPayload,
    ) -> None:
        """Signal from BottomDetector flows through Coordinator to Accumulator,
        gets risk confirmation, and executes trade via wallet.

        Validates: Requirements 3.2 (signal relay within 500ms), 3.7 (risk confirmation)
        """
        # Start accumulator agent
        await accumulator_agent.start()

        # Simulate bottom detector producing a signal and routing through coordinator
        # This mimics the _bottom_signal_callback wired in main.py
        start_time = time.time()
        await coordinator.route_signal(buy_signal, "bottom_detector", target="accumulator")
        elapsed = time.time() - start_time

        # Verify signal was relayed within 500ms deadline (Requirement 3.2)
        assert elapsed < 0.5, f"Signal relay took {elapsed:.3f}s, exceeds 500ms deadline"

        # Verify accumulator received and processed the signal
        assert accumulator_agent._signals_received == 1

        # Verify risk manager was consulted (Requirement 3.7)
        assert accumulator_agent._signals_executed == 1

        # Verify trade was executed via wallet
        mock_wallet.submit_transaction.assert_called_once()

        # Verify coordinator state was updated
        assert coordinator.state.agents["bottom_detector"].last_signal is not None
        assert coordinator.state.agents["bottom_detector"].last_signal.action == "buy"

    @pytest.mark.asyncio
    async def test_signal_callback_from_bottom_detector_routes_correctly(
        self,
        coordinator: AgentCoordinator,
        bottom_agent: BottomDetectorAgent,
        accumulator_agent: AccumulatorAgent,
        mock_wallet: AsyncMock,
        buy_signal: SignalPayload,
    ) -> None:
        """Bottom detector's signal callback routes through coordinator to accumulator.

        This tests the actual callback wiring as done in main.py.
        Validates: Requirements 3.2, 3.7
        """
        await accumulator_agent.start()

        # Use the signal callback that was wired in the coordinator fixture
        # This is the same path as in main.py
        assert bottom_agent._signal_callback is not None
        await bottom_agent._signal_callback(buy_signal, bottom_agent.agent_id)

        # Verify the full flow completed
        assert accumulator_agent._signals_received == 1
        assert accumulator_agent._signals_executed == 1
        mock_wallet.submit_transaction.assert_called_once()

    @pytest.mark.asyncio
    async def test_risk_rejection_stops_trade_execution(
        self,
        coordinator: AgentCoordinator,
        accumulator_agent: AccumulatorAgent,
        risk_agent: RiskManagerAgent,
        mock_wallet: AsyncMock,
        buy_signal: SignalPayload,
    ) -> None:
        """When risk manager rejects, no trade is executed.

        Validates: Requirement 3.7 (risk confirmation required)
        """
        await accumulator_agent.start()

        # Trigger a risk halt so confirm_trade rejects
        await risk_agent.halt_trading("Integration test halt")

        # Route signal through coordinator
        await coordinator.route_signal(buy_signal, "bottom_detector", target="accumulator")

        # Verify signal was received but trade was NOT executed
        assert accumulator_agent._signals_received == 1
        assert accumulator_agent._signals_executed == 0
        mock_wallet.submit_transaction.assert_not_called()


# ---------------------------------------------------------------------------
# Test 2: Halt broadcast stops all trading (Validates: Requirement 3.4)
# ---------------------------------------------------------------------------


class TestHaltBroadcastIntegration:
    """Integration test: halt broadcast stops all trading agents."""

    @pytest.mark.asyncio
    async def test_halt_broadcast_stops_accumulator_trading(
        self,
        coordinator: AgentCoordinator,
        accumulator_agent: AccumulatorAgent,
        mock_wallet: AsyncMock,
        buy_signal: SignalPayload,
    ) -> None:
        """Halt broadcast from coordinator stops accumulator from trading.

        Validates: Requirement 3.4 (halt signal stops all trading)
        """
        await accumulator_agent.start()

        # Verify trading works before halt
        await coordinator.route_signal(buy_signal, "bottom_detector", target="accumulator")
        assert accumulator_agent._signals_executed == 1
        mock_wallet.submit_transaction.reset_mock()

        # Broadcast halt (simulates Risk Manager detecting drawdown)
        await coordinator.broadcast_halt("Portfolio drawdown exceeds 10% threshold")

        # Verify halt state in coordinator
        assert coordinator.state.halt_active is True
        assert "drawdown" in coordinator.state.halt_reason.lower()

        # Verify accumulator is halted
        assert accumulator_agent._halted is True

        # Try to send another signal — should be rejected
        new_signal = SignalPayload(
            action="buy",
            confidence=0.9,
            source_agent="bottom_detector",
            timestamp=int(time.time() * 1000),
            asset_pair="ETH/USDC",
            timeframe="4h",
            indicators={"confluence_score": 0.9},
        )
        await coordinator.route_signal(new_signal, "bottom_detector", target="accumulator")

        # Verify no new trade was executed after halt
        assert accumulator_agent._signals_executed == 1  # Still 1 from before halt
        mock_wallet.submit_transaction.assert_not_called()

    @pytest.mark.asyncio
    async def test_halt_from_risk_manager_propagates_through_system(
        self,
        coordinator: AgentCoordinator,
        accumulator_agent: AccumulatorAgent,
        risk_agent: RiskManagerAgent,
        mock_wallet: AsyncMock,
    ) -> None:
        """Risk manager halt propagates: risk halts → coordinator broadcasts → agents stop.

        Validates: Requirement 3.4 (Risk Manager drawdown triggers halt to all agents)
        """
        await accumulator_agent.start()

        # Simulate risk manager detecting daily loss breach
        # This would normally be triggered by check_daily_loss_limit()
        await risk_agent.halt_trading("Daily loss limit breached: 600 USDC > 5% threshold")

        # Now broadcast halt through coordinator (as would happen in full system)
        await coordinator.broadcast_halt(risk_agent.halt_reason)

        # Verify the entire chain is halted
        assert risk_agent.is_halted is True
        assert coordinator.state.halt_active is True
        assert accumulator_agent._halted is True

        # Verify no trades can execute
        signal = SignalPayload(
            action="buy",
            confidence=0.95,
            source_agent="bottom_detector",
            timestamp=int(time.time() * 1000),
            asset_pair="ETH/USDC",
            timeframe="4h",
            indicators={},
        )
        await coordinator.route_signal(signal, "bottom_detector", target="accumulator")
        assert accumulator_agent._signals_executed == 0
        mock_wallet.submit_transaction.assert_not_called()

    @pytest.mark.asyncio
    async def test_halt_lift_resumes_trading(
        self,
        coordinator: AgentCoordinator,
        accumulator_agent: AccumulatorAgent,
        mock_wallet: AsyncMock,
        buy_signal: SignalPayload,
    ) -> None:
        """After halt is lifted, trading resumes normally.

        Validates: Requirement 3.4 (halt can be lifted)
        """
        await accumulator_agent.start()

        # Halt
        await coordinator.broadcast_halt("Test halt")
        assert accumulator_agent._halted is True

        # Lift halt
        await coordinator.lift_halt()
        accumulator_agent.set_halted(False)

        assert coordinator.state.halt_active is False
        assert accumulator_agent._halted is False

        # Trading should work again
        await coordinator.route_signal(buy_signal, "bottom_detector", target="accumulator")
        assert accumulator_agent._signals_executed == 1
        mock_wallet.submit_transaction.assert_called_once()


# ---------------------------------------------------------------------------
# Test 3: MCP client calling tools through full stack
# (Validates: Requirements 3.2, 3.7 via MCP tool invocation)
# ---------------------------------------------------------------------------


class TestMCPClientFullStack:
    """Integration test: MCP client calling tools through the full stack."""

    @pytest.fixture
    def mcp_server(
        self,
        coordinator: AgentCoordinator,
        risk_agent: RiskManagerAgent,
        mock_wallet: AsyncMock,
        accumulator_agent: AccumulatorAgent,
    ) -> MCPServerApp:
        """Create MCP server wired to real coordinator and agents, as in main.py."""

        async def trade_executor(direction: str, amount: float, pair: str) -> dict:
            """Trade executor that routes through risk manager and wallet."""
            signal = SignalPayload(
                action=direction,
                confidence=1.0,
                source_agent="mcp_client",
                timestamp=int(time.time() * 1000),
                asset_pair=pair,
                timeframe="1m",
                indicators={},
            )
            decision = await risk_agent.confirm_trade(signal)
            if not decision.approved:
                return {
                    "success": False,
                    "tx_hash": "",
                    "amount_executed": 0.0,
                    "error": f"Risk rejected: {decision.reason}",
                }
            from src.mcp_agent.models import TransactionRequest

            tx = TransactionRequest(
                action="swap",
                token_in="USDC" if direction == "buy" else "ETH",
                token_out="ETH" if direction == "buy" else "USDC",
                amount_in=amount,
                min_amount_out=0.0,
                deadline=int(time.time()) + 300,
            )
            result = await mock_wallet.submit_transaction(tx)
            return {
                "success": result.status == "success",
                "tx_hash": result.tx_hash,
                "amount_executed": result.amount_out,
                "error": result.error,
            }

        async def signal_provider() -> list[dict]:
            """Get active signals from coordinator state."""
            signals = []
            for agent_id, agent_state in coordinator.state.agents.items():
                if agent_state.last_signal is not None:
                    sig = agent_state.last_signal
                    signals.append({
                        "action": sig.action,
                        "confidence": sig.confidence,
                        "source_agent": sig.source_agent,
                        "asset_pair": sig.asset_pair,
                        "timestamp": sig.timestamp,
                    })
            return signals

        return MCPServerApp(
            spending_policy=mock_wallet.spending_policy,
            signal_provider=signal_provider,
            trade_executor=trade_executor,
        )

    @pytest.mark.asyncio
    async def test_mcp_execute_trade_through_full_stack(
        self,
        mcp_server: MCPServerApp,
        mock_wallet: AsyncMock,
        accumulator_agent: AccumulatorAgent,
    ) -> None:
        """MCP client execute_manual_trade goes through risk checks and wallet.

        Validates: Requirements 3.7 (risk confirmation in trade path)
        """
        await accumulator_agent.start()

        # Valid API key (32-128 chars)
        api_key = "a" * 32

        # Invoke trade through MCP server full stack
        result = await mcp_server.invoke_tool(
            tool_name="execute_manual_trade",
            params={"direction": "buy", "amount": 100.0, "pair": "ETH/USDC"},
            api_key=api_key,
            client_id="test_client",
        )

        # Verify trade succeeded through the full stack
        assert result["success"] is True
        assert result["tx_hash"] == "0xintegration_test_tx_hash"
        mock_wallet.submit_transaction.assert_called_once()

    @pytest.mark.asyncio
    async def test_mcp_execute_trade_rejected_by_risk(
        self,
        mcp_server: MCPServerApp,
        risk_agent: RiskManagerAgent,
        mock_wallet: AsyncMock,
        accumulator_agent: AccumulatorAgent,
    ) -> None:
        """MCP trade rejected when risk manager halts trading.

        Validates: Requirements 3.4, 3.7
        """
        await accumulator_agent.start()

        # Halt trading via risk manager
        await risk_agent.halt_trading("Test: daily loss exceeded")

        api_key = "b" * 32
        result = await mcp_server.invoke_tool(
            tool_name="execute_manual_trade",
            params={"direction": "buy", "amount": 100.0, "pair": "ETH/USDC"},
            api_key=api_key,
            client_id="test_client",
        )

        # Trade should be rejected by risk manager
        assert result["success"] is False
        assert "Risk rejected" in result.get("error", "")
        mock_wallet.submit_transaction.assert_not_called()

    @pytest.mark.asyncio
    async def test_mcp_get_active_signals_reflects_coordinator_state(
        self,
        mcp_server: MCPServerApp,
        coordinator: AgentCoordinator,
        accumulator_agent: AccumulatorAgent,
        buy_signal: SignalPayload,
    ) -> None:
        """MCP get_active_signals returns signals from coordinator state.

        Validates: Requirement 3.2 (signals flow through coordinator)
        """
        await accumulator_agent.start()

        # Route a signal through coordinator (updates state)
        await coordinator.route_signal(buy_signal, "bottom_detector", target="accumulator")

        api_key = "c" * 32
        result = await mcp_server.invoke_tool(
            tool_name="get_active_signals",
            params={},
            api_key=api_key,
            client_id="test_client",
        )

        # Should return the signal that was routed
        assert isinstance(result, list)
        assert len(result) >= 1
        signal_found = any(
            s.get("action") == "buy" and s.get("source_agent") == "bottom_detector"
            for s in result
        )
        assert signal_found, f"Expected buy signal from bottom_detector in {result}"

    @pytest.mark.asyncio
    async def test_mcp_spending_policy_blocks_excessive_trade(
        self,
        mcp_server: MCPServerApp,
        mock_wallet: AsyncMock,
    ) -> None:
        """MCP trade blocked when amount exceeds spending policy.

        Validates spending policy enforcement in the MCP → wallet path.
        """
        api_key = "d" * 32

        # Try to trade more than per-transaction limit (500 USDC)
        result = await mcp_server.invoke_tool(
            tool_name="execute_manual_trade",
            params={"direction": "buy", "amount": 600.0, "pair": "ETH/USDC"},
            api_key=api_key,
            client_id="test_client",
        )

        # Should be blocked by spending policy
        assert result.get("error") is True or "POLICY_VIOLATION" in str(result)
        mock_wallet.submit_transaction.assert_not_called()
