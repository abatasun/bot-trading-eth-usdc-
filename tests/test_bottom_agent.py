"""Unit tests for BottomDetectorAgent.

Tests the agent's protocol conformance, lifecycle, heartbeat, and
signal production logic.
"""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.mcp_agent.bottom_agent import (
    BottomAgentConfig,
    BottomDetectorAgent,
    BottomDetectorState,
)
from src.mcp_agent.models import SignalPayload


# ---------------------------------------------------------------------------
# Protocol conformance tests
# ---------------------------------------------------------------------------


class TestProtocolConformance:
    """Verify BottomDetectorAgent conforms to AgentProcess protocol."""

    def test_agent_id_is_string(self):
        agent = BottomDetectorAgent()
        assert isinstance(agent.agent_id, str)
        assert agent.agent_id == "bottom_detector"

    def test_has_start_method(self):
        agent = BottomDetectorAgent()
        assert asyncio.iscoroutinefunction(agent.start)

    def test_has_stop_method(self):
        agent = BottomDetectorAgent()
        assert asyncio.iscoroutinefunction(agent.stop)

    def test_has_heartbeat_method(self):
        agent = BottomDetectorAgent()
        assert asyncio.iscoroutinefunction(agent.heartbeat)


# ---------------------------------------------------------------------------
# Heartbeat tests
# ---------------------------------------------------------------------------


class TestHeartbeat:
    """Test heartbeat responses."""

    @pytest.mark.asyncio
    async def test_heartbeat_returns_dict(self):
        agent = BottomDetectorAgent()
        result = await agent.heartbeat()
        assert isinstance(result, dict)
        assert result["agent_id"] == "bottom_detector"
        assert "status" in result
        assert "timestamp" in result

    @pytest.mark.asyncio
    async def test_heartbeat_updates_timestamp(self):
        agent = BottomDetectorAgent()
        before = int(time.time() * 1000)
        result = await agent.heartbeat()
        after = int(time.time() * 1000)
        assert before <= result["timestamp"] <= after

    @pytest.mark.asyncio
    async def test_heartbeat_reports_stopped_when_not_running(self):
        agent = BottomDetectorAgent()
        result = await agent.heartbeat()
        assert result["status"] == "stopped"

    @pytest.mark.asyncio
    async def test_heartbeat_reports_running_after_start(self):
        agent = BottomDetectorAgent(
            config=BottomAgentConfig(cycle_interval=9999)
        )
        # Patch the detection loop to avoid actual network calls
        with patch.object(agent, "_detection_loop", new_callable=AsyncMock):
            await agent.start()
            try:
                result = await agent.heartbeat()
                assert result["status"] == "running"
            finally:
                await agent.stop()


# ---------------------------------------------------------------------------
# Lifecycle tests
# ---------------------------------------------------------------------------


class TestLifecycle:
    """Test start/stop lifecycle."""

    @pytest.mark.asyncio
    async def test_start_initializes_detectors(self):
        agent = BottomDetectorAgent(
            config=BottomAgentConfig(cycle_interval=9999, enable_macro=False)
        )
        with patch.object(agent, "_detection_loop", new_callable=AsyncMock):
            await agent.start()
            try:
                assert agent._bottom_detector is not None
                assert agent._running is True
            finally:
                await agent.stop()

    @pytest.mark.asyncio
    async def test_stop_sets_running_false(self):
        agent = BottomDetectorAgent(
            config=BottomAgentConfig(cycle_interval=9999, enable_macro=False)
        )
        with patch.object(agent, "_detection_loop", new_callable=AsyncMock):
            await agent.start()
            await agent.stop()
            assert agent._running is False

    @pytest.mark.asyncio
    async def test_double_start_is_safe(self):
        agent = BottomDetectorAgent(
            config=BottomAgentConfig(cycle_interval=9999, enable_macro=False)
        )
        with patch.object(agent, "_detection_loop", new_callable=AsyncMock):
            await agent.start()
            await agent.start()  # Should not raise
            await agent.stop()


# ---------------------------------------------------------------------------
# get_current_state tests
# ---------------------------------------------------------------------------


class TestGetCurrentState:
    """Test get_current_state returns proper state snapshot."""

    @pytest.mark.asyncio
    async def test_returns_state_object(self):
        agent = BottomDetectorAgent()
        state = await agent.get_current_state()
        assert isinstance(state, BottomDetectorState)

    @pytest.mark.asyncio
    async def test_state_reflects_not_running(self):
        agent = BottomDetectorAgent()
        state = await agent.get_current_state()
        assert state.is_running is False
        assert state.cycle_count == 0

    @pytest.mark.asyncio
    async def test_state_reflects_running(self):
        agent = BottomDetectorAgent(
            config=BottomAgentConfig(cycle_interval=9999, enable_macro=False)
        )
        with patch.object(agent, "_detection_loop", new_callable=AsyncMock):
            await agent.start()
            try:
                state = await agent.get_current_state()
                assert state.is_running is True
            finally:
                await agent.stop()


# ---------------------------------------------------------------------------
# Signal production tests
# ---------------------------------------------------------------------------


class TestSignalProduction:
    """Test run_detection_cycle signal production logic."""

    @pytest.mark.asyncio
    async def test_returns_none_when_no_buy_signal(self):
        """When detector doesn't produce a buy, returns None."""
        agent = BottomDetectorAgent(
            config=BottomAgentConfig(enable_macro=False)
        )
        # Initialize the detector manually with a state that won't trigger buy
        from src.bottom_detector.config import BottomDetectorSettings
        from src.bottom_detector.detector import BottomDetector
        from src.bottom_detector.models import DetectorState

        agent._bottom_config = BottomDetectorSettings()
        agent._bottom_detector = BottomDetector(
            config=agent._bottom_config,
            state=DetectorState(is_buy_active=False),
        )
        agent._running = True

        # Mock the data fetching to return empty data
        with patch.object(agent, "_fetch_candles", new_callable=AsyncMock, return_value=[]), \
             patch.object(agent, "_fetch_funding_rates", new_callable=AsyncMock, return_value=None), \
             patch.object(agent, "_fetch_exchange_flows", new_callable=AsyncMock, return_value=None), \
             patch("src.mcp_agent.bottom_agent.save_state"):
            signal = await agent.run_detection_cycle()
            # With empty data, score should be 0 → no buy signal
            assert signal is None

    @pytest.mark.asyncio
    async def test_returns_signal_when_buy_active(self):
        """When detector has buy active, returns a SignalPayload."""
        agent = BottomDetectorAgent(
            config=BottomAgentConfig(enable_macro=False)
        )
        from src.bottom_detector.config import BottomDetectorSettings
        from src.bottom_detector.detector import BottomDetector
        from src.bottom_detector.models import ConfluenceResult, DetectorState

        # Create a state where buy is already active
        agent._bottom_config = BottomDetectorSettings()
        agent._bottom_detector = BottomDetector(
            config=agent._bottom_config,
            state=DetectorState(is_buy_active=True, confluence_score=0.8),
        )
        agent._running = True

        # Mock evaluate to return a high-score result that keeps buy active
        mock_result = ConfluenceResult(
            score=0.8,
            status="ok",
            signal_strengths={"volume": 0.9, "mtf_rsi": 0.7},
            signal_available={"volume": True, "mtf_rsi": True},
            effective_weights={"volume": 0.5, "mtf_rsi": 0.5},
            timestamp=int(time.time()),
        )

        with patch.object(agent, "_fetch_candles", new_callable=AsyncMock, return_value=[]), \
             patch.object(agent, "_fetch_funding_rates", new_callable=AsyncMock, return_value=None), \
             patch.object(agent, "_fetch_exchange_flows", new_callable=AsyncMock, return_value=None), \
             patch.object(agent._bottom_detector, "evaluate", return_value=mock_result), \
             patch.object(agent._bottom_detector, "should_buy", return_value=True), \
             patch("src.mcp_agent.bottom_agent.save_state"):
            signal = await agent.run_detection_cycle()

            assert signal is not None
            assert isinstance(signal, SignalPayload)
            assert signal.action == "buy"
            assert signal.source_agent == "bottom_detector"
            assert signal.asset_pair == "ETH/USDC"
            assert 0.0 <= signal.confidence <= 1.0

    @pytest.mark.asyncio
    async def test_signal_payload_has_correct_fields(self):
        """Verify signal payload contains all required fields."""
        agent = BottomDetectorAgent(
            config=BottomAgentConfig(enable_macro=False)
        )
        from src.bottom_detector.config import BottomDetectorSettings
        from src.bottom_detector.detector import BottomDetector
        from src.bottom_detector.models import ConfluenceResult, DetectorState

        agent._bottom_config = BottomDetectorSettings()
        agent._bottom_detector = BottomDetector(
            config=agent._bottom_config,
            state=DetectorState(is_buy_active=True),
        )
        agent._running = True

        mock_result = ConfluenceResult(
            score=0.75,
            status="ok",
            signal_strengths={"volume": 0.8, "mtf_rsi": 0.6, "funding_rate": 0.5},
            signal_available={"volume": True, "mtf_rsi": True, "funding_rate": True},
            effective_weights={},
            timestamp=int(time.time()),
        )

        with patch.object(agent, "_fetch_candles", new_callable=AsyncMock, return_value=[]), \
             patch.object(agent, "_fetch_funding_rates", new_callable=AsyncMock, return_value=None), \
             patch.object(agent, "_fetch_exchange_flows", new_callable=AsyncMock, return_value=None), \
             patch.object(agent._bottom_detector, "evaluate", return_value=mock_result), \
             patch.object(agent._bottom_detector, "should_buy", return_value=True), \
             patch("src.mcp_agent.bottom_agent.save_state"):
            signal = await agent.run_detection_cycle()

            assert signal is not None
            assert signal.action == "buy"
            assert signal.confidence == 0.75
            assert signal.source_agent == "bottom_detector"
            assert signal.timestamp > 0
            assert signal.asset_pair == "ETH/USDC"
            assert signal.timeframe == "4h"
            assert "confluence_score" in signal.indicators
            assert signal.indicators["confluence_score"] == 0.75

    @pytest.mark.asyncio
    async def test_handles_fetch_errors_gracefully(self):
        """Detection cycle should not crash on fetch errors."""
        agent = BottomDetectorAgent(
            config=BottomAgentConfig(enable_macro=False)
        )
        from src.bottom_detector.config import BottomDetectorSettings
        from src.bottom_detector.detector import BottomDetector
        from src.bottom_detector.models import DetectorState

        agent._bottom_config = BottomDetectorSettings()
        agent._bottom_detector = BottomDetector(
            config=agent._bottom_config,
            state=DetectorState(),
        )
        agent._running = True

        # Simulate a network error during candle fetch
        with patch.object(
            agent, "_fetch_candles",
            new_callable=AsyncMock,
            side_effect=Exception("Network error"),
        ), patch("src.mcp_agent.bottom_agent.save_state"):
            # Should not raise, returns None
            signal = await agent.run_detection_cycle()
            assert signal is None
            state = await agent.get_current_state()
            assert state.last_error is not None
