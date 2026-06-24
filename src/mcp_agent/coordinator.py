"""Agent Coordinator module — orchestrates multi-agent lifecycle and communication.

Manages lifecycle (start, stop, health check) of Bottom Detector, Accumulator,
and Risk Manager agents. Handles signal routing, conflict resolution, and
crash recovery via persistent state.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import aiohttp

from src.mcp_agent.models import (
    AgentHealthStatus,
    AgentState,
    CoordinatorState,
    SignalPayload,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Agent priority hierarchy for conflict resolution
# ---------------------------------------------------------------------------

AGENT_PRIORITY: dict[str, int] = {
    "risk_manager": 3,  # Highest
    "bottom_detector": 2,
    "accumulator": 1,  # Lowest
}

# Exponential backoff delays for agent restart (seconds)
RESTART_BACKOFF_DELAYS: list[float] = [10.0, 30.0, 60.0]

# Maximum restart attempts before marking agent as permanently failed
MAX_RESTART_ATTEMPTS: int = 3

# Health check interval in seconds
HEALTH_CHECK_INTERVAL: float = 10.0

# Heartbeat timeout threshold in seconds
HEARTBEAT_TIMEOUT: float = 30.0

# Signal relay deadline in seconds
SIGNAL_RELAY_DEADLINE: float = 0.5

# Conflict detection window in seconds
CONFLICT_WINDOW: float = 2.0


# ---------------------------------------------------------------------------
# Agent process protocol
# ---------------------------------------------------------------------------


class AgentProcess(Protocol):
    """Protocol for agent processes managed by the coordinator."""

    @property
    def agent_id(self) -> str: ...

    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def heartbeat(self) -> dict[str, Any]: ...


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass
class CoordinatorConfig:
    """Configuration for the AgentCoordinator."""

    state_file: Path = field(
        default_factory=lambda: Path("./logs/agent_coordinator_state.json")
    )
    health_check_interval: float = HEALTH_CHECK_INTERVAL
    heartbeat_timeout: float = HEARTBEAT_TIMEOUT
    signal_relay_deadline: float = SIGNAL_RELAY_DEADLINE
    conflict_window: float = CONFLICT_WINDOW

    # Telegram alert config
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    @classmethod
    def from_env(cls) -> CoordinatorConfig:
        """Load coordinator configuration from environment variables."""
        return cls(
            state_file=Path(
                os.getenv(
                    "COORDINATOR_STATE_FILE",
                    "./logs/agent_coordinator_state.json",
                )
            ),
            health_check_interval=float(
                os.getenv("COORDINATOR_HEALTH_INTERVAL", str(HEALTH_CHECK_INTERVAL))
            ),
            heartbeat_timeout=float(
                os.getenv("COORDINATOR_HEARTBEAT_TIMEOUT", str(HEARTBEAT_TIMEOUT))
            ),
            signal_relay_deadline=float(
                os.getenv("COORDINATOR_RELAY_DEADLINE", str(SIGNAL_RELAY_DEADLINE))
            ),
            conflict_window=float(
                os.getenv("COORDINATOR_CONFLICT_WINDOW", str(CONFLICT_WINDOW))
            ),
            telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
            telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", ""),
        )


# ---------------------------------------------------------------------------
# AgentCoordinator implementation
# ---------------------------------------------------------------------------


class AgentCoordinator:
    """Orchestrates multi-agent lifecycle and communication.

    Responsibilities:
    - Start/stop all agents as independent asyncio processes
    - Health check loop pinging agents every 10 seconds
    - Route signals between agents within 500ms deadline
    - Resolve conflicting signals using priority hierarchy
    - Broadcast halt signals to all trading agents
    - Restart failed agents with exponential backoff
    - Persist state atomically for crash recovery
    """

    def __init__(
        self,
        config: CoordinatorConfig | None = None,
        agents: dict[str, AgentProcess] | None = None,
    ) -> None:
        self._config = config or CoordinatorConfig.from_env()
        self._agents: dict[str, AgentProcess] = agents or {}
        self._state = CoordinatorState()
        self._health_check_task: asyncio.Task[None] | None = None
        self._running: bool = False

        # Recent signals buffer for conflict detection (within 2s window)
        self._recent_signals: list[tuple[float, SignalPayload]] = []

        # Signal handlers: agent_id -> callback
        self._signal_handlers: dict[str, Any] = {}

        # Load state from disk if available (crash recovery)
        self._state = self.load_state()

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def state(self) -> CoordinatorState:
        """Return the current coordinator state."""
        return self._state

    @property
    def is_running(self) -> bool:
        """True if the coordinator is actively managing agents."""
        return self._running

    @property
    def config(self) -> CoordinatorConfig:
        """Return the current coordinator configuration."""
        return self._config

    # ------------------------------------------------------------------
    # Agent registration
    # ------------------------------------------------------------------

    def register_agent(self, agent: AgentProcess) -> None:
        """Register an agent process with the coordinator."""
        self._agents[agent.agent_id] = agent
        if agent.agent_id not in self._state.agents:
            self._state.agents[agent.agent_id] = AgentState(
                agent_id=agent.agent_id
            )

    def register_signal_handler(
        self, agent_id: str, handler: Any
    ) -> None:
        """Register a signal handler callback for an agent."""
        self._signal_handlers[agent_id] = handler

    # ------------------------------------------------------------------
    # Lifecycle management
    # ------------------------------------------------------------------

    async def start_all_agents(self) -> None:
        """Spawn all registered agents as independent asyncio processes.

        Each agent is started concurrently. After all agents are started,
        the health check loop begins.
        """
        logger.info("Starting all agents (%d registered)", len(self._agents))
        self._running = True

        # Start each agent concurrently
        start_tasks = []
        for agent_id, agent in self._agents.items():
            start_tasks.append(self._start_single_agent(agent_id, agent))

        results = await asyncio.gather(*start_tasks, return_exceptions=True)

        # Log any startup failures
        for agent_id, result in zip(self._agents.keys(), results):
            if isinstance(result, Exception):
                logger.error(
                    "Failed to start agent '%s': %s", agent_id, result
                )
                self._update_agent_health(agent_id, AgentHealthStatus.UNHEALTHY)
            else:
                self._update_agent_health(agent_id, AgentHealthStatus.HEALTHY)
                self._update_heartbeat(agent_id)

        # Start health check loop
        self._health_check_task = asyncio.create_task(
            self.health_check_loop(), name="coordinator_health_check"
        )

        self.save_state()
        logger.info("All agents started, health check loop active")

    async def _start_single_agent(
        self, agent_id: str, agent: AgentProcess
    ) -> None:
        """Start a single agent process."""
        logger.info("Starting agent: %s", agent_id)
        await agent.start()
        logger.info("Agent started: %s", agent_id)

    async def stop_all_agents(self) -> None:
        """Gracefully stop all agents and the health check loop.

        Sends stop signal to each agent and waits for graceful shutdown.
        """
        logger.info("Stopping all agents")
        self._running = False

        # Cancel health check loop
        if self._health_check_task and not self._health_check_task.done():
            self._health_check_task.cancel()
            try:
                await self._health_check_task
            except asyncio.CancelledError:
                pass
            self._health_check_task = None

        # Stop each agent concurrently
        stop_tasks = []
        for agent_id, agent in self._agents.items():
            stop_tasks.append(self._stop_single_agent(agent_id, agent))

        await asyncio.gather(*stop_tasks, return_exceptions=True)

        self.save_state()
        logger.info("All agents stopped")

    async def _stop_single_agent(
        self, agent_id: str, agent: AgentProcess
    ) -> None:
        """Stop a single agent process gracefully."""
        try:
            logger.info("Stopping agent: %s", agent_id)
            await agent.stop()
            logger.info("Agent stopped: %s", agent_id)
        except Exception as e:
            logger.error("Error stopping agent '%s': %s", agent_id, e)

    # ------------------------------------------------------------------
    # Health check loop
    # ------------------------------------------------------------------

    async def health_check_loop(self) -> None:
        """Continuously ping agents every 10 seconds to verify health.

        If an agent fails to respond within the heartbeat timeout (30s),
        it is marked as unhealthy and restart is attempted.
        """
        logger.info(
            "Health check loop started (interval: %.1fs)",
            self._config.health_check_interval,
        )

        while self._running:
            try:
                await self._perform_health_checks()
                await asyncio.sleep(self._config.health_check_interval)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error("Health check loop error: %s", e)
                await asyncio.sleep(self._config.health_check_interval)

    async def _perform_health_checks(self) -> None:
        """Ping all agents and handle unresponsive ones."""
        now_ms = int(time.time() * 1000)

        for agent_id, agent in self._agents.items():
            agent_state = self._state.agents.get(agent_id)
            if not agent_state:
                continue

            # Skip permanently failed agents
            if agent_state.health_status == AgentHealthStatus.FAILED:
                continue

            try:
                # Attempt heartbeat with timeout
                await asyncio.wait_for(
                    agent.heartbeat(),
                    timeout=self._config.heartbeat_timeout,
                )
                # Heartbeat successful
                self._update_heartbeat(agent_id)
                if agent_state.health_status == AgentHealthStatus.UNHEALTHY:
                    self._update_agent_health(agent_id, AgentHealthStatus.HEALTHY)
                    logger.info("Agent '%s' recovered to healthy", agent_id)

            except (asyncio.TimeoutError, Exception) as e:
                # Check if heartbeat timeout exceeded
                elapsed_ms = now_ms - agent_state.last_heartbeat_ts
                elapsed_s = elapsed_ms / 1000.0

                if elapsed_s > self._config.heartbeat_timeout:
                    logger.warning(
                        "Agent '%s' unresponsive (%.1fs since last heartbeat): %s",
                        agent_id,
                        elapsed_s,
                        e,
                    )
                    self._update_agent_health(
                        agent_id, AgentHealthStatus.UNHEALTHY
                    )

                    # Attempt restart
                    await self.restart_agent(agent_id)

        self.save_state()

    # ------------------------------------------------------------------
    # Signal routing
    # ------------------------------------------------------------------

    async def route_signal(
        self, signal: SignalPayload, source: str, target: str | None = None
    ) -> None:
        """Relay a SignalPayload from source to target agent within 500ms.

        If target is None, routes based on signal type:
        - Bottom Detector signals → Accumulator Agent
        - Risk Manager signals → broadcast to all trading agents

        Checks for conflicting signals within the 2-second window before
        routing.

        Args:
            signal: The signal payload to route.
            source: The source agent identifier.
            target: Optional specific target agent. If None, auto-routes.
        """
        start_time = time.time()

        # Record signal in state
        if source in self._state.agents:
            self._state.agents[source].last_signal = signal
            self._state.last_updated_ts = int(time.time() * 1000)

        # Add to recent signals buffer for conflict detection
        self._recent_signals.append((time.time(), signal))
        self._prune_old_signals()

        # Check for conflicts
        conflicting = self._detect_conflicts()
        if conflicting:
            resolved = self.resolve_conflict(conflicting)
            if resolved is None:
                logger.info("All conflicting signals discarded")
                self.save_state()
                return
            # Only route the winning signal
            signal = resolved

        # Determine target
        if target is None:
            target = self._determine_route_target(source)

        if target is None:
            logger.warning(
                "No route target for signal from '%s'", source
            )
            self.save_state()
            return

        # Route the signal within deadline
        try:
            handler = self._signal_handlers.get(target)
            if handler:
                await asyncio.wait_for(
                    handler(signal),
                    timeout=self._config.signal_relay_deadline,
                )
            else:
                logger.warning(
                    "No signal handler registered for target '%s'", target
                )

            elapsed = time.time() - start_time
            if elapsed > self._config.signal_relay_deadline:
                logger.warning(
                    "Signal relay to '%s' exceeded deadline: %.3fs > %.3fs",
                    target,
                    elapsed,
                    self._config.signal_relay_deadline,
                )

        except asyncio.TimeoutError:
            elapsed = time.time() - start_time
            logger.warning(
                "Signal relay to '%s' timed out after %.3fs",
                target,
                elapsed,
            )

        self.save_state()

    def _determine_route_target(self, source: str) -> str | None:
        """Determine the routing target based on source agent."""
        source_lower = source.lower()
        if "bottom" in source_lower:
            return "accumulator"
        elif "risk" in source_lower:
            # Risk signals broadcast to all (handled separately)
            return None
        elif "accumulator" in source_lower:
            return "risk_manager"
        return None

    def _prune_old_signals(self) -> None:
        """Remove signals older than the conflict window."""
        cutoff = time.time() - self._config.conflict_window
        self._recent_signals = [
            (ts, sig) for ts, sig in self._recent_signals if ts >= cutoff
        ]

    def _detect_conflicts(self) -> list[SignalPayload]:
        """Detect conflicting signals within the 2-second window.

        Conflicts occur when signals have opposing actions:
        - buy vs sell
        - buy/sell vs hold
        """
        if len(self._recent_signals) < 2:
            return []

        signals = [sig for _, sig in self._recent_signals]
        actions = {sig.action for sig in signals}

        # Check for opposing actions
        has_buy = "buy" in actions
        has_sell = "sell" in actions
        has_hold = "hold" in actions

        # Conflict: buy vs sell, or (buy or sell) vs hold
        if (has_buy and has_sell) or ((has_buy or has_sell) and has_hold):
            return signals

        return []

    # ------------------------------------------------------------------
    # Conflict resolution
    # ------------------------------------------------------------------

    def resolve_conflict(
        self, signals: list[SignalPayload]
    ) -> SignalPayload | None:
        """Resolve conflicting signals using priority hierarchy.

        Priority: Risk_Manager_Agent (highest) > Bottom_Detector_Agent > Accumulator_Agent (lowest).

        When multiple agents produce conflicting signals within a 2-second
        window, the signal from the highest-priority agent wins and all
        lower-priority conflicting signals are discarded.

        Args:
            signals: List of conflicting signals to resolve.

        Returns:
            The winning signal, or None if no signals provided.
        """
        if not signals:
            return None

        def get_priority(signal: SignalPayload) -> int:
            """Get priority score for a signal based on its source agent."""
            source_lower = signal.source_agent.lower()
            if "risk" in source_lower:
                return AGENT_PRIORITY["risk_manager"]
            elif "bottom" in source_lower:
                return AGENT_PRIORITY["bottom_detector"]
            elif "accumulator" in source_lower:
                return AGENT_PRIORITY["accumulator"]
            # Default to lowest priority for unknown agents
            return 0

        # Sort by priority (highest first) and pick the winner
        sorted_signals = sorted(signals, key=get_priority, reverse=True)
        winner = sorted_signals[0]

        logger.info(
            "Conflict resolved: '%s' signal from '%s' wins (priority %d)",
            winner.action,
            winner.source_agent,
            get_priority(winner),
        )

        # Log discarded signals
        for sig in sorted_signals[1:]:
            logger.info(
                "Discarded conflicting signal: '%s' from '%s' (priority %d)",
                sig.action,
                sig.source_agent,
                get_priority(sig),
            )

        return winner

    # ------------------------------------------------------------------
    # Halt broadcasting
    # ------------------------------------------------------------------

    async def broadcast_halt(self, reason: str) -> None:
        """Broadcast a halt signal to all trading agents.

        When a halt is broadcast, all trading agents should cancel pending
        orders and refrain from placing new orders until the halt is lifted.

        Args:
            reason: The reason for the halt.
        """
        logger.warning("Broadcasting HALT to all agents: %s", reason)

        self._state.halt_active = True
        self._state.halt_reason = reason
        self._state.last_updated_ts = int(time.time() * 1000)

        # Notify all agents
        halt_tasks = []
        for agent_id, handler in self._signal_handlers.items():
            halt_signal = SignalPayload(
                action="hold",
                confidence=1.0,
                source_agent="coordinator",
                timestamp=int(time.time() * 1000),
                asset_pair="ALL",
                timeframe="1m",
                indicators={"halt": 1.0},
            )
            halt_tasks.append(self._send_halt_to_agent(agent_id, halt_signal))

        await asyncio.gather(*halt_tasks, return_exceptions=True)

        self.save_state()
        logger.warning("HALT broadcast complete: %s", reason)

    async def _send_halt_to_agent(
        self, agent_id: str, halt_signal: SignalPayload
    ) -> None:
        """Send halt signal to a specific agent."""
        handler = self._signal_handlers.get(agent_id)
        if handler:
            try:
                await asyncio.wait_for(handler(halt_signal), timeout=5.0)
            except (asyncio.TimeoutError, Exception) as e:
                logger.error(
                    "Failed to send halt to agent '%s': %s", agent_id, e
                )

    async def lift_halt(self) -> None:
        """Lift the current halt, allowing trading to resume."""
        logger.info("Lifting halt (was: %s)", self._state.halt_reason)
        self._state.halt_active = False
        self._state.halt_reason = ""
        self._state.last_updated_ts = int(time.time() * 1000)
        self.save_state()

    # ------------------------------------------------------------------
    # Agent restart with exponential backoff
    # ------------------------------------------------------------------

    async def restart_agent(self, agent_id: str) -> bool:
        """Restart an agent with exponential backoff (10s, 30s, 60s, max 3 attempts).

        If all 3 restart attempts fail, the agent is marked as permanently
        failed, a halt is broadcast to all trading agents, and a critical
        Telegram alert is sent.

        Args:
            agent_id: The identifier of the agent to restart.

        Returns:
            True if restart succeeded, False if all attempts failed.
        """
        agent = self._agents.get(agent_id)
        agent_state = self._state.agents.get(agent_id)

        if not agent or not agent_state:
            logger.error("Cannot restart unknown agent: %s", agent_id)
            return False

        # Check if already permanently failed
        if agent_state.health_status == AgentHealthStatus.FAILED:
            logger.warning(
                "Agent '%s' is permanently failed, cannot restart", agent_id
            )
            return False

        # Check restart count
        if agent_state.restart_count >= MAX_RESTART_ATTEMPTS:
            await self._mark_permanently_failed(agent_id)
            return False

        # Determine backoff delay based on restart count
        attempt_index = agent_state.restart_count
        if attempt_index >= len(RESTART_BACKOFF_DELAYS):
            await self._mark_permanently_failed(agent_id)
            return False

        delay = RESTART_BACKOFF_DELAYS[attempt_index]

        logger.info(
            "Restarting agent '%s' (attempt %d/%d, delay %.1fs)",
            agent_id,
            attempt_index + 1,
            MAX_RESTART_ATTEMPTS,
            delay,
        )

        # Wait for backoff delay
        await asyncio.sleep(delay)

        # Attempt restart
        try:
            await agent.stop()
        except Exception as e:
            logger.warning(
                "Error stopping agent '%s' before restart: %s", agent_id, e
            )

        try:
            await agent.start()
            # Verify heartbeat after restart
            await asyncio.wait_for(
                agent.heartbeat(), timeout=self._config.heartbeat_timeout
            )

            # Restart successful
            agent_state.restart_count += 1
            self._update_agent_health(agent_id, AgentHealthStatus.HEALTHY)
            self._update_heartbeat(agent_id)
            self.save_state()

            logger.info("Agent '%s' restarted successfully", agent_id)

            # Send notification
            await self._send_telegram_alert(
                f"[COORDINATOR] Agent '{agent_id}' restarted successfully "
                f"(attempt {attempt_index + 1}/{MAX_RESTART_ATTEMPTS})"
            )

            return True

        except Exception as e:
            logger.error(
                "Restart attempt %d failed for agent '%s': %s",
                attempt_index + 1,
                agent_id,
                e,
            )
            agent_state.restart_count += 1
            self.save_state()

            # Check if we've exhausted all attempts
            if agent_state.restart_count >= MAX_RESTART_ATTEMPTS:
                await self._mark_permanently_failed(agent_id)
                return False

            # Notify about failed attempt
            await self._send_telegram_alert(
                f"[COORDINATOR] Agent '{agent_id}' restart attempt "
                f"{attempt_index + 1}/{MAX_RESTART_ATTEMPTS} failed: {e}"
            )

            return False

    async def _mark_permanently_failed(self, agent_id: str) -> None:
        """Mark an agent as permanently failed after exhausting restart attempts.

        Broadcasts halt to all trading agents and sends critical Telegram alert.
        """
        logger.critical(
            "Agent '%s' permanently failed after %d restart attempts",
            agent_id,
            MAX_RESTART_ATTEMPTS,
        )

        self._update_agent_health(agent_id, AgentHealthStatus.FAILED)
        self.save_state()

        # Broadcast halt to all remaining trading agents
        await self.broadcast_halt(
            f"Agent '{agent_id}' permanently failed — manual intervention required"
        )

        # Send critical Telegram alert
        await self._send_telegram_alert(
            f"🚨 [CRITICAL] Agent '{agent_id}' has PERMANENTLY FAILED "
            f"after {MAX_RESTART_ATTEMPTS} restart attempts. "
            f"All trading halted. Manual intervention required."
        )

    # ------------------------------------------------------------------
    # State persistence (atomic write)
    # ------------------------------------------------------------------

    def save_state(self) -> None:
        """Persist coordinator state atomically (temp file then replace).

        Writes state to a temporary file first, then atomically replaces
        the target file. This prevents corruption from partial writes.
        """
        self._state.last_updated_ts = int(time.time() * 1000)
        state_file = self._config.state_file

        try:
            state_file.parent.mkdir(parents=True, exist_ok=True)

            # Serialize state to JSON
            state_json = self._state.model_dump_json(indent=2)

            # Write to temp file in the same directory (for atomic rename)
            fd, tmp_path = tempfile.mkstemp(
                dir=str(state_file.parent),
                prefix=".coordinator_state_",
                suffix=".tmp",
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(state_json)
                    f.flush()
                    os.fsync(f.fileno())

                # Atomic replace (on Windows, need to remove target first)
                if os.name == "nt" and state_file.exists():
                    os.replace(tmp_path, str(state_file))
                else:
                    os.replace(tmp_path, str(state_file))

            except Exception:
                # Clean up temp file on failure
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise

        except Exception as e:
            logger.error("Failed to save coordinator state: %s", e)

    def load_state(self) -> CoordinatorState:
        """Load coordinator state from disk for crash recovery.

        If the state file doesn't exist or is corrupted, returns a fresh
        CoordinatorState.

        Returns:
            The loaded CoordinatorState, or a fresh one if loading fails.
        """
        state_file = self._config.state_file

        if not state_file.exists():
            logger.info(
                "No existing state file at %s, starting fresh", state_file
            )
            return CoordinatorState()

        try:
            raw = state_file.read_text(encoding="utf-8")
            state = CoordinatorState.model_validate_json(raw)
            logger.info(
                "Loaded coordinator state: %d agents, halt_active=%s",
                len(state.agents),
                state.halt_active,
            )
            return state

        except Exception as e:
            logger.error(
                "Failed to load coordinator state from %s: %s. Starting fresh.",
                state_file,
                e,
            )
            return CoordinatorState()

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _update_agent_health(
        self, agent_id: str, status: AgentHealthStatus
    ) -> None:
        """Update an agent's health status in the coordinator state."""
        if agent_id in self._state.agents:
            self._state.agents[agent_id].health_status = status
            self._state.last_updated_ts = int(time.time() * 1000)

    def _update_heartbeat(self, agent_id: str) -> None:
        """Update an agent's last heartbeat timestamp."""
        if agent_id in self._state.agents:
            self._state.agents[agent_id].last_heartbeat_ts = int(
                time.time() * 1000
            )

    async def _send_telegram_alert(self, message: str) -> None:
        """Send a Telegram alert to the configured chat."""
        token = self._config.telegram_bot_token
        chat_id = self._config.telegram_chat_id

        if not token or not chat_id:
            logger.warning(
                "Telegram not configured — alert not sent: %s", message
            )
            return

        url = f"https://api.telegram.org/bot{token}/sendMessage"
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    url,
                    json={"chat_id": chat_id, "text": message[:4000]},
                    timeout=aiohttp.ClientTimeout(total=20),
                ) as resp:
                    if resp.status >= 400:
                        body = await resp.text()
                        logger.warning(
                            "Telegram alert HTTP %s: %s", resp.status, body
                        )
        except Exception as e:
            logger.warning("Telegram alert send failed: %s", e)
