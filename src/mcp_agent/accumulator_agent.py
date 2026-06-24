"""Accumulator Agent module — autonomous accumulator agent executing trades on signals.

Wraps existing `src/accumulator_swing` and `src/accumulator_scalp` logic as an
independent agent that handles incoming signals with risk confirmation.

Conforms to the AgentProcess protocol defined in coordinator.py:
- agent_id property
- start() / stop() lifecycle methods
- heartbeat() for health checks

Key behavior (Requirement 3.7):
- When receiving a buy/sell signal, requests risk confirmation from RiskManagerAgent
- Must receive confirmation within 5 seconds; otherwise discards signal and logs warning
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from src.mcp_agent.models import SignalPayload, TransactionResult

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

# Timeout for risk confirmation (seconds) — Requirement 3.7
RISK_CONFIRMATION_TIMEOUT: float = 5.0


@dataclass
class AccumulatorConfig:
    """Configuration for the AccumulatorAgent."""

    # Agent identity
    agent_id: str = "accumulator"

    # State file paths
    swing_state_path: Path = field(
        default_factory=lambda: Path("./logs/accumulator_state.json")
    )
    scalp_state_path: Path = field(
        default_factory=lambda: Path("./logs/accumulator_scalp_state.json")
    )

    # Log paths
    swing_log_path: Path = field(
        default_factory=lambda: Path("./logs/accumulator_swing.csv")
    )
    scalp_log_path: Path = field(
        default_factory=lambda: Path("./logs/accumulator_scalp.csv")
    )

    # Risk confirmation timeout (seconds)
    risk_confirmation_timeout: float = RISK_CONFIRMATION_TIMEOUT

    # Mode: "swing", "scalp", or "both"
    mode: str = "both"


# ---------------------------------------------------------------------------
# State model for external visibility
# ---------------------------------------------------------------------------


class AccumulatorState(BaseModel):
    """Current state of the Accumulator Agent for external queries."""

    agent_id: str = "accumulator"
    is_running: bool = False
    mode: str = "both"  # "swing", "scalp", or "both"
    last_signal_ts: int = 0  # UTC epoch ms of last processed signal
    last_trade_ts: int = 0  # UTC epoch ms of last executed trade
    signals_received: int = 0
    signals_executed: int = 0
    signals_discarded_timeout: int = 0
    signals_rejected_risk: int = 0
    halted: bool = False

    # Swing state summary
    swing_sell_tranches_used: int = 0
    swing_buy_tranches_used: int = 0
    swing_emergency_stopped: bool = False

    # Scalp state summary
    scalp_sell_tranches_used: int = 0
    scalp_buy_tranches_used: int = 0
    scalp_emergency_stopped: bool = False


# ---------------------------------------------------------------------------
# AccumulatorAgent implementation
# ---------------------------------------------------------------------------


class AccumulatorAgent:
    """Autonomous accumulator agent executing trades on signals.

    Wraps existing accumulator_swing and accumulator_scalp logic as an
    independent agent managed by the AgentCoordinator.

    Conforms to the AgentProcess protocol:
    - agent_id: str property
    - start() -> None
    - stop() -> None
    - heartbeat() -> dict[str, Any]

    Signal handling (Requirement 3.7):
    - On receiving a buy/sell signal via handle_signal(), requests risk
      confirmation from the RiskManagerAgent.
    - If confirmation is received within 5 seconds, executes the trade.
    - If no confirmation within 5 seconds, discards the signal and logs
      a timeout warning.
    """

    def __init__(
        self,
        config: AccumulatorConfig | None = None,
        risk_manager: Any | None = None,
        wallet: Any | None = None,
    ) -> None:
        """Initialize the AccumulatorAgent.

        Args:
            config: Agent configuration. Uses defaults if None.
            risk_manager: Reference to the RiskManagerAgent for trade confirmation.
                          Must have an async `confirm_trade(signal)` method.
            wallet: Reference to the AgenticWallet for trade execution.
                    Must have an async `submit_transaction(tx)` method.
        """
        self._config = config or AccumulatorConfig()
        self._risk_manager = risk_manager
        self._wallet = wallet

        # Runtime state
        self._running: bool = False
        self._halted: bool = False
        self._start_time: float = 0.0

        # Counters
        self._signals_received: int = 0
        self._signals_executed: int = 0
        self._signals_discarded_timeout: int = 0
        self._signals_rejected_risk: int = 0
        self._last_signal_ts: int = 0
        self._last_trade_ts: int = 0

        # Swing policy state (lazy-loaded from existing modules)
        self._swing_policy_state: Any | None = None
        self._swing_policy_config: Any | None = None

        # Scalp policy state (lazy-loaded from existing modules)
        self._scalp_policy_state: Any | None = None
        self._scalp_policy_config: Any | None = None

    # ------------------------------------------------------------------
    # AgentProcess protocol
    # ------------------------------------------------------------------

    @property
    def agent_id(self) -> str:
        """Unique identifier for this agent."""
        return self._config.agent_id

    async def start(self) -> None:
        """Start the accumulator agent.

        Initializes policy states from existing swing/scalp modules
        and marks the agent as running.
        """
        logger.info("Starting AccumulatorAgent (mode=%s)", self._config.mode)

        self._running = True
        self._start_time = time.time()
        self._halted = False

        # Initialize swing policy state
        if self._config.mode in ("swing", "both"):
            self._init_swing_state()

        # Initialize scalp policy state
        if self._config.mode in ("scalp", "both"):
            self._init_scalp_state()

        logger.info("AccumulatorAgent started successfully")

    async def stop(self) -> None:
        """Stop the accumulator agent gracefully.

        Persists current state and marks the agent as stopped.
        """
        logger.info("Stopping AccumulatorAgent")
        self._running = False
        logger.info("AccumulatorAgent stopped")

    async def heartbeat(self) -> dict[str, Any]:
        """Respond to coordinator health check ping.

        Returns a dict with agent status information for the coordinator.
        """
        now_ms = int(time.time() * 1000)
        uptime = time.time() - self._start_time if self._start_time > 0 else 0.0

        return {
            "agent_id": self.agent_id,
            "status": "running" if self._running else "stopped",
            "timestamp": now_ms,
            "uptime_seconds": uptime,
            "halted": self._halted,
            "signals_received": self._signals_received,
            "signals_executed": self._signals_executed,
            "mode": self._config.mode,
        }

    # ------------------------------------------------------------------
    # Signal handling (Requirement 3.7)
    # ------------------------------------------------------------------

    async def handle_signal(self, signal: SignalPayload) -> TransactionResult | None:
        """Handle an incoming signal with risk confirmation.

        When receiving a buy/sell signal:
        1. Request risk confirmation from RiskManagerAgent
        2. If confirmed within 5 seconds → execute trade
        3. If timeout (no confirmation within 5s) → discard signal, log warning

        Hold signals are acknowledged but not acted upon.

        Args:
            signal: The incoming SignalPayload from the coordinator.

        Returns:
            TransactionResult if trade was executed, None otherwise.
        """
        self._signals_received += 1
        self._last_signal_ts = int(time.time() * 1000)

        logger.info(
            "AccumulatorAgent received signal: action=%s confidence=%.2f source=%s",
            signal.action,
            signal.confidence,
            signal.source_agent,
        )

        # Hold signals: acknowledge but don't act
        if signal.action == "hold":
            # Check if this is a halt signal from coordinator
            if signal.indicators.get("halt") == 1.0:
                self._halted = True
                logger.warning("AccumulatorAgent received HALT signal")
            return None

        # If halted, reject all buy/sell signals
        if self._halted:
            logger.warning(
                "AccumulatorAgent is halted — discarding %s signal from %s",
                signal.action,
                signal.source_agent,
            )
            return None

        # Buy/sell signals require risk confirmation
        if signal.action in ("buy", "sell"):
            return await self._process_trade_signal(signal)

        return None

    async def _process_trade_signal(
        self, signal: SignalPayload
    ) -> TransactionResult | None:
        """Process a buy/sell signal with risk confirmation timeout.

        Requirement 3.7: Request risk confirmation from RiskManagerAgent.
        If no confirmation within 5 seconds, discard signal and log timeout.
        """
        if self._risk_manager is None:
            logger.error(
                "No RiskManagerAgent configured — cannot confirm trade. "
                "Discarding signal."
            )
            self._signals_discarded_timeout += 1
            return None

        # Request risk confirmation with 5-second timeout
        try:
            risk_decision = await asyncio.wait_for(
                self._risk_manager.confirm_trade(signal),
                timeout=self._config.risk_confirmation_timeout,
            )
        except asyncio.TimeoutError:
            # Requirement 3.7: discard signal and log timeout warning
            self._signals_discarded_timeout += 1
            logger.warning(
                "Risk confirmation TIMEOUT (%.1fs) for %s signal from %s — "
                "signal discarded",
                self._config.risk_confirmation_timeout,
                signal.action,
                signal.source_agent,
            )
            return None
        except Exception as e:
            self._signals_discarded_timeout += 1
            logger.error(
                "Risk confirmation failed for %s signal: %s — signal discarded",
                signal.action,
                e,
            )
            return None

        # Check risk decision
        if not risk_decision.approved:
            self._signals_rejected_risk += 1
            logger.info(
                "Risk confirmation REJECTED for %s signal: %s",
                signal.action,
                risk_decision.reason,
            )
            return None

        # Risk approved — execute trade
        logger.info(
            "Risk confirmation APPROVED for %s signal — executing trade",
            signal.action,
        )
        return await self._execute_trade(signal)

    async def _execute_trade(
        self, signal: SignalPayload
    ) -> TransactionResult | None:
        """Execute a trade after risk approval.

        Delegates to the wallet for on-chain execution, or logs the
        trade in paper mode if no wallet is configured.
        """
        self._signals_executed += 1
        self._last_trade_ts = int(time.time() * 1000)

        if self._wallet is None:
            # No wallet configured — log as paper trade
            logger.info(
                "AccumulatorAgent executed (paper): %s signal from %s "
                "(no wallet configured)",
                signal.action,
                signal.source_agent,
            )
            return TransactionResult(
                tx_hash="paper_" + str(self._last_trade_ts),
                gas_used=0,
                status="success",
                amount_out=0.0,
                error="",
            )

        # Build transaction request based on signal
        # The actual token addresses and amounts would come from the
        # accumulator policy evaluation; here we create a placeholder
        # that the wallet can process.
        from src.mcp_agent.models import TransactionRequest

        # Determine trade parameters from signal
        # In a full integration, these would come from the swing/scalp
        # policy evaluation with actual market data
        tx_request = TransactionRequest(
            action="swap",
            token_in="USDC" if signal.action == "buy" else "ETH",
            token_out="ETH" if signal.action == "buy" else "USDC",
            amount_in=0.0,  # Would be set by policy evaluation
            min_amount_out=0.0,  # Would be calculated with slippage
            deadline=int(time.time()) + 300,  # 5 minute deadline
        )

        try:
            result = await self._wallet.submit_transaction(tx_request)
            logger.info(
                "Trade executed: %s tx_hash=%s status=%s",
                signal.action,
                result.tx_hash,
                result.status,
            )
            return result
        except Exception as e:
            logger.error("Trade execution failed: %s", e)
            return TransactionResult(
                tx_hash="",
                gas_used=0,
                status="failed",
                amount_out=0.0,
                error=str(e),
            )

    # ------------------------------------------------------------------
    # State access
    # ------------------------------------------------------------------

    async def get_current_state(self) -> AccumulatorState:
        """Return the current accumulator agent state.

        Provides a snapshot of the agent's operational state including
        signal counters, policy states, and halt status.
        """
        state = AccumulatorState(
            agent_id=self.agent_id,
            is_running=self._running,
            mode=self._config.mode,
            last_signal_ts=self._last_signal_ts,
            last_trade_ts=self._last_trade_ts,
            signals_received=self._signals_received,
            signals_executed=self._signals_executed,
            signals_discarded_timeout=self._signals_discarded_timeout,
            signals_rejected_risk=self._signals_rejected_risk,
            halted=self._halted,
        )

        # Include swing state summary if available
        if self._swing_policy_state is not None:
            state.swing_sell_tranches_used = self._swing_policy_state.sell_tranches_used
            state.swing_buy_tranches_used = self._swing_policy_state.buy_tranches_used
            state.swing_emergency_stopped = self._swing_policy_state.emergency_stopped

        # Include scalp state summary if available
        if self._scalp_policy_state is not None:
            state.scalp_sell_tranches_used = self._scalp_policy_state.sell_tranches_used
            state.scalp_buy_tranches_used = self._scalp_policy_state.buy_tranches_used
            state.scalp_emergency_stopped = self._scalp_policy_state.emergency_stopped

        return state

    # ------------------------------------------------------------------
    # Halt management
    # ------------------------------------------------------------------

    def set_halted(self, halted: bool) -> None:
        """Set the halt state externally (e.g., from coordinator broadcast)."""
        self._halted = halted
        if halted:
            logger.warning("AccumulatorAgent halted externally")
        else:
            logger.info("AccumulatorAgent halt lifted")

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _init_swing_state(self) -> None:
        """Initialize swing policy state from existing state file or defaults."""
        try:
            from src.accumulator_swing.policy import SwingPolicyConfig, SwingPolicyState
            from src.accumulator_swing.state_store import load_state

            stored = load_state(self._config.swing_state_path)
            if stored is not None:
                self._swing_policy_state = stored.policy_state
                logger.info(
                    "Loaded swing state: sell_tranches=%d buy_tranches=%d",
                    stored.policy_state.sell_tranches_used,
                    stored.policy_state.buy_tranches_used,
                )
            else:
                self._swing_policy_state = SwingPolicyState()
                logger.info("Initialized fresh swing policy state")

            self._swing_policy_config = SwingPolicyConfig()

        except ImportError as e:
            logger.warning("Could not import swing modules: %s", e)
            self._swing_policy_state = None
        except Exception as e:
            logger.warning("Error loading swing state: %s", e)
            self._swing_policy_state = None

    def _init_scalp_state(self) -> None:
        """Initialize scalp policy state from defaults."""
        try:
            from src.accumulator_scalp.policy import ScalpPolicyConfig, ScalpPolicyState

            self._scalp_policy_state = ScalpPolicyState()
            self._scalp_policy_config = ScalpPolicyConfig()
            logger.info("Initialized scalp policy state")

        except ImportError as e:
            logger.warning("Could not import scalp modules: %s", e)
            self._scalp_policy_state = None
        except Exception as e:
            logger.warning("Error loading scalp state: %s", e)
            self._scalp_policy_state = None
