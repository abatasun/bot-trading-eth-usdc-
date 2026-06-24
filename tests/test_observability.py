"""Unit tests for the observability module.

Tests cover:
- LatencyTracker percentile calculations
- AgentHealthTracker status, heartbeat, and error tracking
- StateTransitionEmitter event emission
- MCPToolLogger invocation logging with param truncation
- LatencyViolationMonitor threshold detection
- ObservabilityManager facade integration
"""

import time

import pytest

from src.mcp_agent.models import (
    AgentStatus,
    HealthResponse,
    LatencyMetrics,
    StateTransitionEvent,
)
from src.mcp_agent.observability import (
    HEARTBEAT_TIMEOUT_SECONDS,
    LATENCY_VIOLATION_THRESHOLD,
    MAX_PARAM_LOG_LENGTH,
    AgentHealthTracker,
    LatencyTracker,
    LatencyViolationMonitor,
    MCPToolLogger,
    ObservabilityManager,
    StateTransitionEmitter,
)


# ---------------------------------------------------------------------------
# LatencyTracker Tests
# ---------------------------------------------------------------------------


class TestLatencyTracker:
    """Tests for LatencyTracker percentile calculations."""

    def test_empty_tracker_returns_zeros(self) -> None:
        tracker = LatencyTracker()
        metrics = tracker.get_metrics()
        assert metrics.p50_ms == 0.0
        assert metrics.p95_ms == 0.0
        assert metrics.p99_ms == 0.0

    def test_single_measurement(self) -> None:
        tracker = LatencyTracker()
        tracker.record(100.0)
        metrics = tracker.get_metrics()
        assert metrics.p50_ms == 100.0
        assert metrics.p95_ms == 100.0
        assert metrics.p99_ms == 100.0

    def test_multiple_measurements_percentiles(self) -> None:
        tracker = LatencyTracker()
        # Record 100 values from 1 to 100
        for i in range(1, 101):
            tracker.record(float(i))

        metrics = tracker.get_metrics()
        # p50 should be around 50
        assert 49.0 <= metrics.p50_ms <= 51.0
        # p95 should be around 95
        assert 94.0 <= metrics.p95_ms <= 96.0
        # p99 should be around 99
        assert 98.0 <= metrics.p99_ms <= 100.0

    def test_rolling_window_prunes_old_measurements(self) -> None:
        tracker = LatencyTracker(window_seconds=1.0)
        # Record with old timestamp
        old_ts = time.time() - 2.0
        tracker.record(999.0, timestamp=old_ts)
        # Record with current timestamp
        tracker.record(50.0)

        metrics = tracker.get_metrics()
        # Old measurement should be pruned
        assert metrics.p50_ms == 50.0
        assert tracker.count == 1

    def test_count_property(self) -> None:
        tracker = LatencyTracker()
        assert tracker.count == 0
        tracker.record(10.0)
        tracker.record(20.0)
        assert tracker.count == 2


# ---------------------------------------------------------------------------
# AgentHealthTracker Tests
# ---------------------------------------------------------------------------


class TestAgentHealthTracker:
    """Tests for AgentHealthTracker."""

    def test_register_agent(self) -> None:
        tracker = AgentHealthTracker()
        tracker.register_agent("test_agent")
        health = tracker.get_health("test_agent")
        assert health is not None
        assert health.agent_id == "test_agent"
        assert health.status == AgentStatus.STOPPED

    def test_update_status_to_running_sets_start_time(self) -> None:
        tracker = AgentHealthTracker()
        tracker.register_agent("agent1")
        tracker.update_status("agent1", AgentStatus.RUNNING)

        health = tracker.get_health("agent1")
        assert health is not None
        assert health.status == AgentStatus.RUNNING
        # Uptime should be >= 0 (may be 0.0 if test runs instantly)
        assert health.uptime_seconds >= 0.0
        # Verify start_time was actually set
        state = tracker._agents["agent1"]
        assert state.start_time > 0

    def test_update_heartbeat(self) -> None:
        tracker = AgentHealthTracker()
        tracker.register_agent("agent1")
        tracker.update_heartbeat("agent1")

        health = tracker.get_health("agent1")
        assert health is not None
        assert health.last_heartbeat != ""

    def test_error_count_within_60_minutes(self) -> None:
        tracker = AgentHealthTracker()
        tracker.register_agent("agent1")
        tracker.record_error("agent1")
        tracker.record_error("agent1")
        tracker.record_error("agent1")

        health = tracker.get_health("agent1")
        assert health is not None
        assert health.error_count_60m == 3

    def test_get_all_health(self) -> None:
        tracker = AgentHealthTracker()
        tracker.register_agent("agent1")
        tracker.register_agent("agent2")

        all_health = tracker.get_all_health()
        assert len(all_health) == 2
        ids = {h.agent_id for h in all_health}
        assert ids == {"agent1", "agent2"}

    def test_heartbeat_timeout_detection(self) -> None:
        tracker = AgentHealthTracker()
        tracker.register_agent("agent1")
        tracker.update_status("agent1", AgentStatus.RUNNING)

        # Set heartbeat to 31 seconds ago
        state = tracker._agents["agent1"]
        state.last_heartbeat = time.time() - 31.0

        assert tracker.check_heartbeat_timeout("agent1") is True

    def test_heartbeat_within_threshold(self) -> None:
        tracker = AgentHealthTracker()
        tracker.register_agent("agent1")
        tracker.update_status("agent1", AgentStatus.RUNNING)
        tracker.update_heartbeat("agent1")

        assert tracker.check_heartbeat_timeout("agent1") is False

    def test_unknown_agent_returns_none(self) -> None:
        tracker = AgentHealthTracker()
        assert tracker.get_health("nonexistent") is None


# ---------------------------------------------------------------------------
# StateTransitionEmitter Tests
# ---------------------------------------------------------------------------


class TestStateTransitionEmitter:
    """Tests for StateTransitionEmitter."""

    def test_emit_event(self) -> None:
        emitter = StateTransitionEmitter()
        event = emitter.emit(
            agent_id="agent1",
            previous_state=AgentStatus.STOPPED,
            new_state=AgentStatus.RUNNING,
            reason="startup",
        )

        assert event.agent_id == "agent1"
        assert event.previous_state == AgentStatus.STOPPED
        assert event.new_state == AgentStatus.RUNNING
        assert event.reason == "startup"
        assert event.timestamp != ""

    def test_reason_truncated_to_256_chars(self) -> None:
        emitter = StateTransitionEmitter()
        long_reason = "x" * 500
        event = emitter.emit(
            agent_id="agent1",
            previous_state=AgentStatus.RUNNING,
            new_state=AgentStatus.ERROR,
            reason=long_reason,
        )

        assert len(event.reason) == 256

    def test_events_list_accumulates(self) -> None:
        emitter = StateTransitionEmitter()
        emitter.emit("a1", AgentStatus.STOPPED, AgentStatus.STARTING, "boot")
        emitter.emit("a1", AgentStatus.STARTING, AgentStatus.RUNNING, "ready")

        assert len(emitter.events) == 2

    def test_get_recent_events_with_limit(self) -> None:
        emitter = StateTransitionEmitter()
        for i in range(10):
            emitter.emit(f"a{i}", AgentStatus.STOPPED, AgentStatus.RUNNING, "")

        recent = emitter.get_recent_events(limit=3)
        assert len(recent) == 3


# ---------------------------------------------------------------------------
# MCPToolLogger Tests
# ---------------------------------------------------------------------------


class TestMCPToolLogger:
    """Tests for MCPToolLogger."""

    def test_log_successful_invocation(self) -> None:
        logger_inst = MCPToolLogger()
        inv = logger_inst.log_invocation(
            tool_name="get_market_status",
            caller="client_123",
            params={"pair": "ETH/USDC"},
            response_time_ms=45.5,
            success=True,
        )

        assert inv.tool_name == "get_market_status"
        assert inv.caller == "client_123"
        assert inv.status == "success"
        assert inv.response_time_ms == 45.5

    def test_log_failed_invocation(self) -> None:
        logger_inst = MCPToolLogger()
        inv = logger_inst.log_invocation(
            tool_name="execute_manual_trade",
            caller="client_456",
            params={"direction": "buy"},
            response_time_ms=1200.0,
            success=False,
        )

        assert inv.status == "failure"

    def test_params_truncated_to_1024_chars(self) -> None:
        logger_inst = MCPToolLogger()
        long_params = "a" * 2000
        inv = logger_inst.log_invocation(
            tool_name="test_tool",
            caller="caller",
            params=long_params,
            response_time_ms=10.0,
            success=True,
        )

        assert len(inv.params) == MAX_PARAM_LOG_LENGTH

    def test_get_recent_invocations(self) -> None:
        logger_inst = MCPToolLogger()
        for i in range(5):
            logger_inst.log_invocation(
                f"tool_{i}", "caller", {}, float(i), True
            )

        recent = logger_inst.get_recent(limit=3)
        assert len(recent) == 3


# ---------------------------------------------------------------------------
# LatencyViolationMonitor Tests
# ---------------------------------------------------------------------------


class TestLatencyViolationMonitor:
    """Tests for LatencyViolationMonitor."""

    def test_no_violation_at_threshold(self) -> None:
        monitor = LatencyViolationMonitor()
        # Exactly at threshold — not a violation (must be strictly greater)
        assert monitor.check_latency(LATENCY_VIOLATION_THRESHOLD) is False
        assert monitor.violation_count == 0

    def test_violation_above_threshold(self) -> None:
        monitor = LatencyViolationMonitor()
        assert monitor.check_latency(2.001) is True
        assert monitor.violation_count == 1

    def test_no_violation_below_threshold(self) -> None:
        monitor = LatencyViolationMonitor()
        assert monitor.check_latency(1.5) is False
        assert monitor.violation_count == 0

    def test_violation_count_increments(self) -> None:
        monitor = LatencyViolationMonitor()
        monitor.check_latency(3.0)
        monitor.check_latency(2.5)
        monitor.check_latency(1.0)  # Not a violation
        assert monitor.violation_count == 2

    def test_reset(self) -> None:
        monitor = LatencyViolationMonitor()
        monitor.check_latency(5.0)
        monitor.reset()
        assert monitor.violation_count == 0


# ---------------------------------------------------------------------------
# ObservabilityManager Integration Tests
# ---------------------------------------------------------------------------


class TestObservabilityManager:
    """Tests for the ObservabilityManager facade."""

    def test_register_and_transition_agent(self) -> None:
        mgr = ObservabilityManager()
        mgr.register_agent("agent1")

        event = mgr.transition_agent_state(
            "agent1", AgentStatus.RUNNING, "started"
        )

        assert event is not None
        assert event.new_state == AgentStatus.RUNNING
        assert event.previous_state == AgentStatus.STOPPED

    def test_no_event_on_same_state(self) -> None:
        mgr = ObservabilityManager()
        mgr.register_agent("agent1")
        mgr.transition_agent_state("agent1", AgentStatus.RUNNING, "started")

        # Transition to same state should return None
        event = mgr.transition_agent_state("agent1", AgentStatus.RUNNING, "")
        assert event is None

    def test_heartbeat_timeout_marks_unresponsive(self) -> None:
        mgr = ObservabilityManager()
        mgr.register_agent("agent1")
        mgr.transition_agent_state("agent1", AgentStatus.RUNNING, "started")

        # Set heartbeat to old timestamp
        state = mgr.health_tracker._agents["agent1"]
        state.last_heartbeat = time.time() - 31.0

        unresponsive = mgr.check_heartbeat_timeouts()
        assert "agent1" in unresponsive

        # Verify state transitioned to ERROR
        health = mgr.health_tracker.get_health("agent1")
        assert health is not None
        assert health.status == AgentStatus.ERROR

    def test_record_signal_propagation_latency_with_violation(self) -> None:
        mgr = ObservabilityManager()
        # Record a latency that exceeds 2s threshold (2001ms)
        mgr.record_signal_propagation_latency(2001.0)

        assert mgr.latency_violations.violation_count == 1
        metrics = mgr.latency_signal_propagation.get_metrics()
        assert metrics.p50_ms == 2001.0

    def test_log_tool_invocation(self) -> None:
        mgr = ObservabilityManager()
        inv = mgr.log_tool_invocation(
            tool_name="get_market_status",
            caller="test_client",
            params={"pair": "ETH/USDC"},
            response_time_ms=50.0,
            success=True,
        )

        assert inv.tool_name == "get_market_status"
        assert inv.status == "success"

    def test_get_agent_metrics_for_bots_response(self) -> None:
        mgr = ObservabilityManager()
        mgr.register_agent("agent1")
        mgr.transition_agent_state("agent1", AgentStatus.RUNNING, "started")

        metrics = mgr.get_agent_metrics_for_bots_response()
        assert "agents" in metrics
        assert "latency" in metrics
        assert "latency_violations" in metrics
        assert "updated_at" in metrics

    def test_get_health_endpoint_data(self) -> None:
        mgr = ObservabilityManager()
        mgr.register_agent("agent1")
        mgr.register_agent("agent2")

        data = mgr.get_health_endpoint_data()
        assert len(data) == 2
        assert all(isinstance(h, HealthResponse) for h in data)

    def test_metrics_caching_within_interval(self) -> None:
        mgr = ObservabilityManager()
        mgr.register_agent("agent1")

        # First call computes metrics
        metrics1 = mgr.get_agent_metrics_for_bots_response()
        # Second call within 10s should return cached
        metrics2 = mgr.get_agent_metrics_for_bots_response()
        assert metrics1 == metrics2
