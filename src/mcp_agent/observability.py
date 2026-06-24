"""Observability module — health endpoints, latency metrics, and monitoring.

Provides /api/agents/health endpoint, state transition event emission,
latency percentile tracking (p50, p95, p99), and MCP tool invocation logging.

Requirements: 8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 8.7
"""

from __future__ import annotations

import logging
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from src.mcp_agent.models import (
    AgentStatus,
    HealthResponse,
    LatencyMetrics,
    StateTransitionEvent,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Rolling window duration for latency metrics (seconds)
LATENCY_WINDOW_SECONDS: float = 300.0  # 5 minutes

# Heartbeat timeout threshold (seconds)
HEARTBEAT_TIMEOUT_SECONDS: float = 30.0

# Inter-agent communication latency violation threshold (seconds)
LATENCY_VIOLATION_THRESHOLD: float = 2.0

# Maximum parameter length for MCP tool invocation logging
MAX_PARAM_LOG_LENGTH: int = 1024

# Interval for updating /api/bots with agent metrics (seconds)
METRICS_UPDATE_INTERVAL: float = 10.0

# Error count window (seconds) — errors within last 60 minutes
ERROR_COUNT_WINDOW_SECONDS: float = 3600.0


# ---------------------------------------------------------------------------
# Latency Tracker
# ---------------------------------------------------------------------------


class LatencyTracker:
    """Tracks latency measurements and computes rolling percentiles.

    Maintains a deque of (timestamp, latency_ms) tuples within a rolling
    5-minute window. Computes p50, p95, p99 on demand.
    """

    def __init__(self, window_seconds: float = LATENCY_WINDOW_SECONDS) -> None:
        self._window_seconds = window_seconds
        self._measurements: deque[tuple[float, float]] = deque()

    def record(self, latency_ms: float, timestamp: float | None = None) -> None:
        """Record a latency measurement.

        Args:
            latency_ms: The latency value in milliseconds.
            timestamp: Optional timestamp (epoch seconds). Defaults to now.
        """
        ts = timestamp if timestamp is not None else time.time()
        self._measurements.append((ts, latency_ms))
        self._prune()

    def get_metrics(self) -> LatencyMetrics:
        """Compute p50, p95, p99 over the rolling window.

        Returns:
            LatencyMetrics with computed percentiles. Returns zeros if no
            measurements are available.
        """
        self._prune()

        if not self._measurements:
            return LatencyMetrics(p50_ms=0.0, p95_ms=0.0, p99_ms=0.0)

        values = sorted(v for _, v in self._measurements)
        n = len(values)

        p50 = self._percentile(values, n, 50)
        p95 = self._percentile(values, n, 95)
        p99 = self._percentile(values, n, 99)

        return LatencyMetrics(p50_ms=p50, p95_ms=p95, p99_ms=p99)

    @property
    def count(self) -> int:
        """Number of measurements in the current window."""
        self._prune()
        return len(self._measurements)

    def _prune(self) -> None:
        """Remove measurements older than the rolling window."""
        cutoff = time.time() - self._window_seconds
        while self._measurements and self._measurements[0][0] < cutoff:
            self._measurements.popleft()

    @staticmethod
    def _percentile(sorted_values: list[float], n: int, pct: int) -> float:
        """Compute a percentile from sorted values using nearest-rank method.

        Args:
            sorted_values: Pre-sorted list of values.
            n: Length of the list.
            pct: Percentile to compute (0-100).

        Returns:
            The percentile value.
        """
        if n == 0:
            return 0.0
        # Nearest-rank method
        rank = (pct / 100.0) * n
        index = int(rank)
        if index >= n:
            index = n - 1
        if index < 0:
            index = 0
        return sorted_values[index]


# ---------------------------------------------------------------------------
# Agent Health Tracker
# ---------------------------------------------------------------------------


@dataclass
class AgentObservableState:
    """Internal observable state for a single agent."""

    agent_id: str
    status: AgentStatus = AgentStatus.STOPPED
    start_time: float = 0.0  # epoch seconds when agent started
    last_heartbeat: float = 0.0  # epoch seconds of last heartbeat
    error_timestamps: list[float] = field(default_factory=list)


class AgentHealthTracker:
    """Tracks per-agent health status, uptime, heartbeat, and error counts.

    Provides data for the /api/agents/health endpoint (Requirement 8.1).
    """

    def __init__(self) -> None:
        self._agents: dict[str, AgentObservableState] = {}

    def register_agent(self, agent_id: str) -> None:
        """Register an agent for health tracking."""
        if agent_id not in self._agents:
            self._agents[agent_id] = AgentObservableState(agent_id=agent_id)

    def update_status(self, agent_id: str, status: AgentStatus) -> None:
        """Update an agent's status.

        If transitioning to RUNNING, records start_time for uptime calculation.
        """
        state = self._agents.get(agent_id)
        if state is None:
            self.register_agent(agent_id)
            state = self._agents[agent_id]

        if status == AgentStatus.RUNNING and state.status != AgentStatus.RUNNING:
            state.start_time = time.time()

        if status == AgentStatus.ERROR:
            state.error_timestamps.append(time.time())

        state.status = status

    def update_heartbeat(self, agent_id: str) -> None:
        """Record a heartbeat for an agent."""
        state = self._agents.get(agent_id)
        if state is None:
            self.register_agent(agent_id)
            state = self._agents[agent_id]
        state.last_heartbeat = time.time()

    def record_error(self, agent_id: str) -> None:
        """Record an error occurrence for an agent."""
        state = self._agents.get(agent_id)
        if state is None:
            self.register_agent(agent_id)
            state = self._agents[agent_id]
        state.error_timestamps.append(time.time())

    def get_health(self, agent_id: str) -> HealthResponse | None:
        """Get health response for a single agent.

        Returns None if agent is not registered.
        """
        state = self._agents.get(agent_id)
        if state is None:
            return None

        now = time.time()

        # Calculate uptime
        if state.status == AgentStatus.RUNNING and state.start_time > 0:
            uptime = now - state.start_time
        else:
            uptime = 0.0

        # Format last heartbeat as ISO-8601
        if state.last_heartbeat > 0:
            last_hb = datetime.fromtimestamp(
                state.last_heartbeat, tz=timezone.utc
            ).isoformat()
        else:
            last_hb = ""

        # Count errors in last 60 minutes
        error_cutoff = now - ERROR_COUNT_WINDOW_SECONDS
        error_count = sum(
            1 for ts in state.error_timestamps if ts >= error_cutoff
        )

        # Prune old error timestamps to prevent unbounded growth
        state.error_timestamps = [
            ts for ts in state.error_timestamps if ts >= error_cutoff
        ]

        return HealthResponse(
            agent_id=agent_id,
            status=state.status,
            uptime_seconds=round(uptime, 2),
            last_heartbeat=last_hb,
            error_count_60m=error_count,
        )

    def get_all_health(self) -> list[HealthResponse]:
        """Get health responses for all registered agents.

        Returns:
            List of HealthResponse objects for the /api/agents/health endpoint.
        """
        results = []
        for agent_id in self._agents:
            health = self.get_health(agent_id)
            if health is not None:
                results.append(health)
        return results

    def check_heartbeat_timeout(self, agent_id: str) -> bool:
        """Check if an agent's heartbeat has timed out (>30s old).

        Args:
            agent_id: The agent to check.

        Returns:
            True if the heartbeat is older than 30 seconds (unresponsive).
        """
        state = self._agents.get(agent_id)
        if state is None:
            return False

        if state.last_heartbeat <= 0:
            # No heartbeat ever received — consider unresponsive if agent
            # is supposed to be running
            return state.status == AgentStatus.RUNNING

        elapsed = time.time() - state.last_heartbeat
        return elapsed > HEARTBEAT_TIMEOUT_SECONDS


# ---------------------------------------------------------------------------
# State Transition Event Emitter
# ---------------------------------------------------------------------------


class StateTransitionEmitter:
    """Emits structured events when agents transition between states.

    Requirement 8.2: Emit structured event containing agent_id, previous_state,
    new_state, timestamp (UTC ISO-8601), and reason (up to 256 chars).
    """

    def __init__(self) -> None:
        self._event_log: list[StateTransitionEvent] = []

    def emit(
        self,
        agent_id: str,
        previous_state: AgentStatus,
        new_state: AgentStatus,
        reason: str = "",
    ) -> StateTransitionEvent:
        """Emit a state transition event.

        Args:
            agent_id: The agent that transitioned.
            previous_state: The state before transition.
            new_state: The state after transition.
            reason: Reason for the transition (truncated to 256 chars).

        Returns:
            The emitted StateTransitionEvent.
        """
        # Truncate reason to 256 characters
        truncated_reason = reason[:256]

        event = StateTransitionEvent(
            agent_id=agent_id,
            previous_state=previous_state,
            new_state=new_state,
            timestamp=datetime.now(timezone.utc).isoformat(),
            reason=truncated_reason,
        )

        self._event_log.append(event)

        logger.info(
            "State transition: agent=%s, %s -> %s, reason=%s",
            agent_id,
            previous_state.value,
            new_state.value,
            truncated_reason,
        )

        return event

    @property
    def events(self) -> list[StateTransitionEvent]:
        """Return all emitted events."""
        return list(self._event_log)

    def get_recent_events(self, limit: int = 100) -> list[StateTransitionEvent]:
        """Return the most recent events.

        Args:
            limit: Maximum number of events to return.

        Returns:
            List of recent StateTransitionEvent objects.
        """
        return self._event_log[-limit:]


# ---------------------------------------------------------------------------
# MCP Tool Invocation Logger
# ---------------------------------------------------------------------------


@dataclass
class MCPToolInvocation:
    """Record of a single MCP tool invocation."""

    tool_name: str
    caller: str
    params: str  # Truncated to 1024 chars
    response_time_ms: float
    status: str  # "success" or "failure"
    timestamp: str  # UTC ISO-8601


class MCPToolLogger:
    """Logs all MCP tool invocations with required fields.

    Requirement 8.6: Log tool name, caller identity, parameters (truncated
    to 1024 chars), response time in ms, and success/failure status.
    """

    def __init__(self) -> None:
        self._invocations: deque[MCPToolInvocation] = deque(maxlen=10000)

    def log_invocation(
        self,
        tool_name: str,
        caller: str,
        params: Any,
        response_time_ms: float,
        success: bool,
    ) -> MCPToolInvocation:
        """Log an MCP tool invocation.

        Args:
            tool_name: Name of the MCP tool called.
            caller: Identity of the caller.
            params: Parameters passed to the tool (will be truncated).
            response_time_ms: Response time in milliseconds.
            success: Whether the invocation succeeded.

        Returns:
            The logged MCPToolInvocation record.
        """
        # Convert params to string and truncate to 1024 chars
        params_str = str(params)
        if len(params_str) > MAX_PARAM_LOG_LENGTH:
            params_str = params_str[:MAX_PARAM_LOG_LENGTH]

        status = "success" if success else "failure"

        invocation = MCPToolInvocation(
            tool_name=tool_name,
            caller=caller,
            params=params_str,
            response_time_ms=round(response_time_ms, 2),
            status=status,
            timestamp=datetime.now(timezone.utc).isoformat(),
        )

        self._invocations.append(invocation)

        logger.info(
            "MCP tool invocation: tool=%s, caller=%s, params=%s, "
            "response_time=%.2fms, status=%s",
            tool_name,
            caller,
            params_str,
            response_time_ms,
            status,
        )

        return invocation

    @property
    def invocations(self) -> list[MCPToolInvocation]:
        """Return all logged invocations."""
        return list(self._invocations)

    def get_recent(self, limit: int = 100) -> list[MCPToolInvocation]:
        """Return the most recent invocations."""
        items = list(self._invocations)
        return items[-limit:]


# ---------------------------------------------------------------------------
# Latency Violation Monitor
# ---------------------------------------------------------------------------


class LatencyViolationMonitor:
    """Monitors inter-agent communication latency and logs violations.

    Requirement 8.5: Log warning and increment counter when inter-agent
    communication latency is strictly greater than 2 seconds.
    """

    def __init__(
        self, threshold_seconds: float = LATENCY_VIOLATION_THRESHOLD
    ) -> None:
        self._threshold_seconds = threshold_seconds
        self._violation_count: int = 0

    def check_latency(self, latency_seconds: float) -> bool:
        """Check if a latency measurement violates the threshold.

        Args:
            latency_seconds: The measured latency in seconds.

        Returns:
            True if the latency is a violation (strictly > threshold).
        """
        if latency_seconds > self._threshold_seconds:
            self._violation_count += 1
            logger.warning(
                "Latency violation: inter-agent communication %.3fs > %.1fs "
                "(violation count: %d)",
                latency_seconds,
                self._threshold_seconds,
                self._violation_count,
            )
            return True
        return False

    @property
    def violation_count(self) -> int:
        """Total number of latency violations detected."""
        return self._violation_count

    def reset(self) -> None:
        """Reset the violation counter."""
        self._violation_count = 0


# ---------------------------------------------------------------------------
# Observability Manager (Facade)
# ---------------------------------------------------------------------------


class ObservabilityManager:
    """Central observability facade coordinating all monitoring components.

    Integrates:
    - Agent health tracking (/api/agents/health) — Req 8.1
    - State transition event emission — Req 8.2
    - Latency metrics (p50, p95, p99 rolling 5-min) — Req 8.3
    - /api/bots metrics update at ≤10s interval — Req 8.4
    - Latency violation monitoring — Req 8.5
    - MCP tool invocation logging — Req 8.6
    - Heartbeat timeout detection — Req 8.7
    """

    def __init__(self) -> None:
        # Health tracking (Req 8.1)
        self.health_tracker = AgentHealthTracker()

        # State transition events (Req 8.2)
        self.state_emitter = StateTransitionEmitter()

        # Latency metrics per category (Req 8.3)
        self.latency_signal_propagation = LatencyTracker()
        self.latency_trade_execution = LatencyTracker()
        self.latency_mcp_response = LatencyTracker()
        self.latency_wallet_api = LatencyTracker()

        # Latency violation monitor (Req 8.5)
        self.latency_violations = LatencyViolationMonitor()

        # MCP tool invocation logger (Req 8.6)
        self.tool_logger = MCPToolLogger()

        # Last metrics update timestamp for /api/bots (Req 8.4)
        self._last_metrics_update: float = 0.0

        # Cached agent metrics for /api/bots response
        self._cached_agent_metrics: dict[str, Any] = {}

    # ------------------------------------------------------------------
    # Agent lifecycle (Req 8.1, 8.2, 8.7)
    # ------------------------------------------------------------------

    def register_agent(self, agent_id: str) -> None:
        """Register an agent for observability tracking."""
        self.health_tracker.register_agent(agent_id)

    def transition_agent_state(
        self,
        agent_id: str,
        new_state: AgentStatus,
        reason: str = "",
    ) -> StateTransitionEvent | None:
        """Transition an agent to a new state, emitting an event.

        Args:
            agent_id: The agent transitioning.
            new_state: The target state.
            reason: Reason for the transition.

        Returns:
            The emitted StateTransitionEvent, or None if no transition occurred.
        """
        health = self.health_tracker.get_health(agent_id)
        if health is None:
            self.register_agent(agent_id)
            previous_state = AgentStatus.STOPPED
        else:
            previous_state = health.status

        # Only emit if state actually changed
        if previous_state == new_state:
            return None

        # Update health tracker
        self.health_tracker.update_status(agent_id, new_state)

        # Emit state transition event (Req 8.2)
        event = self.state_emitter.emit(
            agent_id=agent_id,
            previous_state=previous_state,
            new_state=new_state,
            reason=reason,
        )

        return event

    def record_heartbeat(self, agent_id: str) -> None:
        """Record a heartbeat for an agent."""
        self.health_tracker.update_heartbeat(agent_id)

    def check_heartbeat_timeouts(self) -> list[str]:
        """Check all agents for heartbeat timeouts.

        Requirement 8.7: Mark agent as "unresponsive" (error state) when
        heartbeat is >30s old.

        Returns:
            List of agent IDs that were marked as unresponsive.
        """
        unresponsive_agents: list[str] = []

        for agent_id in list(self.health_tracker._agents.keys()):
            state = self.health_tracker._agents[agent_id]

            # Only check agents that are supposed to be running
            if state.status not in (AgentStatus.RUNNING, AgentStatus.STARTING):
                continue

            if self.health_tracker.check_heartbeat_timeout(agent_id):
                # Mark as unresponsive (error state) — Req 8.7
                self.transition_agent_state(
                    agent_id=agent_id,
                    new_state=AgentStatus.ERROR,
                    reason="heartbeat timeout",
                )
                unresponsive_agents.append(agent_id)

        return unresponsive_agents

    # ------------------------------------------------------------------
    # Latency recording (Req 8.3, 8.5)
    # ------------------------------------------------------------------

    def record_signal_propagation_latency(self, latency_ms: float) -> None:
        """Record signal propagation latency between agents.

        Also checks for latency violations (Req 8.5).
        """
        self.latency_signal_propagation.record(latency_ms)
        # Check violation (convert ms to seconds for threshold check)
        self.latency_violations.check_latency(latency_ms / 1000.0)

    def record_trade_execution_latency(self, latency_ms: float) -> None:
        """Record trade execution latency."""
        self.latency_trade_execution.record(latency_ms)

    def record_mcp_response_latency(self, latency_ms: float) -> None:
        """Record MCP request response latency."""
        self.latency_mcp_response.record(latency_ms)

    def record_wallet_api_latency(self, latency_ms: float) -> None:
        """Record Agentic Wallet API response latency."""
        self.latency_wallet_api.record(latency_ms)

    def get_all_latency_metrics(self) -> dict[str, LatencyMetrics]:
        """Get latency metrics for all tracked categories.

        Returns:
            Dict mapping category name to LatencyMetrics.
        """
        return {
            "signal_propagation": self.latency_signal_propagation.get_metrics(),
            "trade_execution": self.latency_trade_execution.get_metrics(),
            "mcp_response": self.latency_mcp_response.get_metrics(),
            "wallet_api": self.latency_wallet_api.get_metrics(),
        }

    # ------------------------------------------------------------------
    # MCP tool invocation logging (Req 8.6)
    # ------------------------------------------------------------------

    def log_tool_invocation(
        self,
        tool_name: str,
        caller: str,
        params: Any,
        response_time_ms: float,
        success: bool,
    ) -> MCPToolInvocation:
        """Log an MCP tool invocation.

        Requirement 8.6: Log tool name, caller identity, parameters
        (truncated to 1024 chars), response time ms, success/failure.
        """
        return self.tool_logger.log_invocation(
            tool_name=tool_name,
            caller=caller,
            params=params,
            response_time_ms=response_time_ms,
            success=success,
        )

    # ------------------------------------------------------------------
    # /api/bots metrics update (Req 8.4)
    # ------------------------------------------------------------------

    def get_agent_metrics_for_bots_response(self) -> dict[str, Any]:
        """Get agent metrics for inclusion in /api/bots response.

        Requirement 8.4: Update at interval ≤10 seconds.

        Returns:
            Dict with per-agent status, latency summaries, and error counts.
        """
        now = time.time()

        # Only recompute if more than 10 seconds since last update
        if now - self._last_metrics_update < METRICS_UPDATE_INTERVAL:
            return self._cached_agent_metrics

        # Recompute metrics
        health_list = self.health_tracker.get_all_health()
        latency_metrics = self.get_all_latency_metrics()

        self._cached_agent_metrics = {
            "agents": [h.model_dump() for h in health_list],
            "latency": {
                k: v.model_dump() for k, v in latency_metrics.items()
            },
            "latency_violations": self.latency_violations.violation_count,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

        self._last_metrics_update = now
        return self._cached_agent_metrics

    # ------------------------------------------------------------------
    # Health endpoint data (Req 8.1)
    # ------------------------------------------------------------------

    def get_health_endpoint_data(self) -> list[HealthResponse]:
        """Get data for /api/agents/health endpoint.

        Requirement 8.1: Return per-agent status, uptime, last heartbeat,
        error count within last 60 minutes.
        """
        return self.health_tracker.get_all_health()
