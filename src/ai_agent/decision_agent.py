"""Main orchestrator for the Trading Decision Agent.

Ties all components together: ConfigManager, SignalAggregator,
CompositeScorer, DecisionGenerator, PositionSizer, TradeJournal.

Runs an evaluation loop at a configurable interval (default 15 min),
supports advisory and active modes, adaptive weight adjustment,
emergency stop detection, and Telegram notifications.

Requirements covered: 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 8.1, 8.2, 8.3, 8.4, 8.5, 8.6
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable, Coroutine, Optional

import aiohttp

from src.ai_agent.composite_scorer import CompositeScorer
from src.ai_agent.config_manager import ConfigManager
from src.ai_agent.decision_generator import DecisionGenerator
from src.ai_agent.models import (
    AgentConfig,
    AgentState,
    DecisionOutput,
    PortfolioSnapshot,
    SignalBundle,
    TradeAction,
)
from src.ai_agent.signal_adapters import SignalAdapter
from src.ai_agent.signal_aggregator import SignalAggregator
from src.ai_agent.trade_journal import TradeJournal

logger = logging.getLogger("ai_agent.orchestrator")

# State files to check for emergency stop
_EMERGENCY_STATE_FILES = [
    Path("logs/accumulator_state.json"),
    Path("logs/bottom_detector_state.json"),
]

# Output paths
_DECISION_OUTPUT_PATH = Path("logs/ai_agent_decision.json")
_LOG_OUTPUT_PATH = Path("logs/ai_agent_log.jsonl")

# Performance threshold (seconds)
_CYCLE_PERF_WARNING_SEC = 30.0

# Consecutive unavailable cycles before critical alert
_MAX_CONSECUTIVE_UNAVAILABLE = 3


class AgentStatus:
    """Current agent status for CLI display."""

    def __init__(
        self,
        mode: str,
        state: AgentState,
        config: AgentConfig,
        last_decision: Optional[DecisionOutput],
        signal_availability: dict[str, bool],
        is_paused: bool,
        emergency_stopped: bool,
    ) -> None:
        self.mode = mode
        self.state = state
        self.config = config
        self.last_decision = last_decision
        self.signal_availability = signal_availability
        self.is_paused = is_paused
        self.emergency_stopped = emergency_stopped

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for JSON serialization."""
        decision_dict = None
        if self.last_decision is not None:
            decision_dict = {
                "action": self.last_decision.action.value,
                "confidence": self.last_decision.confidence,
                "composite_score": self.last_decision.composite_score,
                "recommended_size": self.last_decision.recommended_size,
                "reasoning": self.last_decision.reasoning,
                "timestamp": self.last_decision.timestamp,
                "decision_id": self.last_decision.decision_id,
            }

        return {
            "mode": self.mode,
            "is_paused": self.is_paused,
            "emergency_stopped": self.emergency_stopped,
            "evaluation_count": self.state.evaluation_count,
            "consecutive_unavailable_cycles": self.state.consecutive_unavailable_cycles,
            "started_at": self.state.started_at,
            "last_decision": decision_dict,
            "signal_availability": self.signal_availability,
            "config_summary": {
                "eval_interval_sec": self.config.eval_interval_sec,
                "buy_threshold": self.config.buy_threshold,
                "sell_threshold": self.config.sell_threshold,
                "signal_weights": self.config.signal_weights,
            },
        }


# Type alias for the Telegram send function (for easy mocking)
TelegramSendFn = Callable[[str], Coroutine[Any, Any, None]]


async def _noop_telegram(message: str) -> None:
    """No-op Telegram sender used when notifications are disabled."""
    pass


class TradingDecisionAgent:
    """Main orchestrator for the Trading Decision Agent.

    Initializes all components and runs the evaluation loop.
    Supports advisory mode (log + Telegram only) and active mode
    (forward decisions to execution layer).
    """

    def __init__(
        self,
        config_path: Optional[Path] = None,
        adapters: Optional[dict[str, SignalAdapter]] = None,
        telegram_send_fn: Optional[TelegramSendFn] = None,
        portfolio_fn: Optional[Callable[[], Coroutine[Any, Any, PortfolioSnapshot]]] = None,
        execute_fn: Optional[Callable[[DecisionOutput], Coroutine[Any, Any, bool]]] = None,
    ) -> None:
        """Initialize the Trading Decision Agent.

        Parameters
        ----------
        config_path : Path | None
            Path to the config JSON file. Defaults to config/ai_agent_config.json.
        adapters : dict[str, SignalAdapter] | None
            Signal adapters to use. If None, no signals will be collected.
        telegram_send_fn : TelegramSendFn | None
            Async function to send Telegram messages. If None, notifications are disabled.
        portfolio_fn : callable | None
            Async function returning current PortfolioSnapshot.
            If None, a default snapshot with zero balances is used.
        execute_fn : callable | None
            Async function to execute a trade decision (active mode).
            Receives DecisionOutput, returns True on success.
        """
        # Config
        self._config_manager = ConfigManager(
            path=config_path or Path("config/ai_agent_config.json")
        )
        self._config = self._config_manager.load()

        # Mode from environment variable
        self._mode = os.environ.get("AI_AGENT_MODE", "advisory").lower()
        if self._mode not in ("advisory", "active"):
            logger.warning(
                "Invalid AI_AGENT_MODE '%s', defaulting to 'advisory'",
                self._mode,
            )
            self._mode = "advisory"

        # Components
        self._adapters = adapters or {}
        self._aggregator = SignalAggregator(
            adapters=self._adapters, config=self._config
        )
        self._scorer = CompositeScorer(aggregator=self._aggregator)
        self._decision_generator = DecisionGenerator(emergency_stopped=False)
        self._journal = TradeJournal()

        # External functions
        self._telegram_send = telegram_send_fn or _noop_telegram
        self._portfolio_fn = portfolio_fn
        self._execute_fn = execute_fn

        # Runtime state
        self._state = AgentState(started_at=int(time.time()))
        self._is_paused = False
        self._running = False
        self._last_signal_availability: dict[str, bool] = {}

        # Effective weights (adjusted by adaptive learning)
        self._effective_weights: dict[str, float] = dict(self._config.signal_weights)

    @property
    def mode(self) -> str:
        """Current operating mode: 'advisory' or 'active'."""
        return self._mode

    @property
    def state(self) -> AgentState:
        """Current agent runtime state."""
        return self._state

    @property
    def is_paused(self) -> bool:
        """Whether the agent is paused due to consecutive unavailable cycles."""
        return self._is_paused

    async def run_loop(self) -> None:
        """Main evaluation loop running at configured interval.

        Sends startup notification, then loops until stopped.
        Checks for config hot-reload each cycle.
        """
        self._running = True
        logger.info(
            "Trading Decision Agent starting in '%s' mode (interval=%ds)",
            self._mode,
            self._config.eval_interval_sec,
        )

        # Send startup notification
        await self._send_startup_notification()

        try:
            while self._running:
                # Check for config hot-reload
                if self._config_manager.check_reload():
                    self._config = self._config_manager.config
                    self._aggregator.config = self._config
                    logger.info("Config reloaded during run loop")

                # Run evaluation if not paused
                if not self._is_paused:
                    await self.evaluate_once()
                else:
                    # Check if any source has recovered
                    await self._check_recovery()

                # Wait for next cycle
                await asyncio.sleep(self._config.eval_interval_sec)
        except asyncio.CancelledError:
            logger.info("Agent run loop cancelled")
        finally:
            self._running = False

    def stop(self) -> None:
        """Signal the run loop to stop."""
        self._running = False

    async def evaluate_once(self) -> DecisionOutput:
        """Execute a single evaluation cycle.

        Steps:
        1. Check emergency stop
        2. Collect signals
        3. Apply adaptive weight adjustment
        4. Compute composite score
        5. Generate decision
        6. Record in journal
        7. Write output files
        8. Send notifications
        9. Forward to execution (active mode)

        Returns
        -------
        DecisionOutput
            The decision produced by this cycle.
        """
        cycle_start = time.time()
        self._state.evaluation_count += 1

        # Step 1: Check emergency stop
        emergency = await self._check_emergency_stop()
        self._decision_generator.emergency_stopped = emergency

        # Step 2: Collect signals
        bundle = await self._aggregator.collect(timeout_sec=5.0)

        # Track signal availability
        self._last_signal_availability = {
            source_id: source_id not in bundle.unavailable_sources
            for source_id in self._adapters
        }

        # Check all-unavailable condition
        if len(bundle.signals) == 0:
            self._state.consecutive_unavailable_cycles += 1
            logger.warning(
                "All signals unavailable (consecutive=%d)",
                self._state.consecutive_unavailable_cycles,
            )

            if self._state.consecutive_unavailable_cycles >= _MAX_CONSECUTIVE_UNAVAILABLE:
                await self._handle_all_unavailable()
        else:
            self._state.consecutive_unavailable_cycles = 0

        # Step 3: Apply adaptive weight adjustment
        self._apply_adaptive_weights()

        # Step 4: Compute composite score
        score = self._scorer.calculate(bundle, self._config)

        # Step 5: Get portfolio snapshot
        portfolio = await self._get_portfolio()

        # Step 6: Generate decision
        decision = self._decision_generator.generate(
            score=score,
            state=self._state,
            portfolio=portfolio,
            config=self._config,
        )

        # Update state timestamps
        if decision.action == TradeAction.BUY and decision.suppressed_by is None:
            self._state.last_buy_ts = decision.timestamp
        elif decision.action == TradeAction.SELL and decision.suppressed_by is None:
            self._state.last_sell_ts = decision.timestamp

        self._state.last_decision = decision

        # Step 7: Record in journal (only for buy/sell)
        if decision.action != TradeAction.HOLD:
            try:
                self._journal.record_decision(decision, bundle)
            except Exception as e:
                logger.error("Failed to record decision in journal: %s", e)

        # Step 8: Write output files
        await self._write_decision_output(decision)
        self._write_log_entry(decision, bundle, score)

        # Step 9: Send Telegram notifications
        await self._send_decision_notification(decision, portfolio)

        # Step 10: Forward to execution (active mode)
        if (
            self._mode == "active"
            and decision.action != TradeAction.HOLD
            and decision.suppressed_by is None
            and self._execute_fn is not None
        ):
            try:
                success = await self._execute_fn(decision)
                if success:
                    logger.info("Trade executed successfully: %s", decision.decision_id)
                else:
                    logger.error("Trade execution failed: %s", decision.decision_id)
                    await self._telegram_send(
                        f"⚠️ [AI Agent] Trade execution FAILED\n"
                        f"Action: {decision.action.value}\n"
                        f"Decision ID: {decision.decision_id}"
                    )
            except Exception as e:
                logger.error("Trade execution error: %s", e)
                await self._telegram_send(
                    f"⚠️ [AI Agent] Trade execution ERROR: {e}\n"
                    f"Decision ID: {decision.decision_id}"
                )

        # Step 11: Performance check
        cycle_duration = time.time() - cycle_start
        if cycle_duration > _CYCLE_PERF_WARNING_SEC:
            logger.warning(
                "Evaluation cycle took %.1fs (threshold=%.1fs). "
                "Slowest source may need investigation.",
                cycle_duration,
                _CYCLE_PERF_WARNING_SEC,
            )

        return decision

    async def _check_emergency_stop(self) -> bool:
        """Check if emergency stop is active in any state file.

        Reads accumulator_state.json and bottom_detector_state.json
        for the 'emergency_stopped' flag.

        Returns
        -------
        bool
            True if emergency stop is active.
        """
        for state_file in _EMERGENCY_STATE_FILES:
            try:
                if not state_file.exists():
                    continue
                with open(state_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if data.get("emergency_stopped", False):
                    logger.warning(
                        "Emergency stop active in %s", state_file
                    )
                    return True
            except (json.JSONDecodeError, OSError) as e:
                logger.error(
                    "Error reading state file %s: %s", state_file, e
                )
                # Don't trigger emergency stop on read errors
                continue

        return False

    def get_status(self) -> AgentStatus:
        """Get current agent state for CLI display.

        Returns
        -------
        AgentStatus
            Current status including mode, state, config, and availability.
        """
        return AgentStatus(
            mode=self._mode,
            state=self._state,
            config=self._config,
            last_decision=self._state.last_decision,
            signal_availability=self._last_signal_availability,
            is_paused=self._is_paused,
            emergency_stopped=self._decision_generator.emergency_stopped,
        )

    def _apply_adaptive_weights(self) -> None:
        """Adjust signal weights based on trade journal hit rates.

        Rules (Requirement 5.4, 5.5):
        - If a source's 30-day hit rate < 40%: reduce weight by 50%
        - If a source's 30-day hit rate > 60%: boost weight by 25% (capped at 2x base)

        Effective weights are stored separately and applied to the config
        for the current cycle.
        """
        base_weights = self._config.signal_weights
        new_weights: dict[str, float] = {}

        for source_id, base_weight in base_weights.items():
            hit_rate = self._journal.get_hit_rate(source_id, window_days=30)

            if hit_rate is None:
                # No data — use base weight
                new_weights[source_id] = base_weight
                continue

            if hit_rate < self._config.weight_reduction_threshold:
                # Underperforming: reduce by 50%
                adjusted = base_weight * (1.0 - self._config.weight_reduction_factor)
                new_weights[source_id] = adjusted
                logger.warning(
                    "Source '%s' underperforming (hit_rate=%.1f%% < %.1f%%). "
                    "Weight reduced: %.4f -> %.4f",
                    source_id,
                    hit_rate * 100,
                    self._config.weight_reduction_threshold * 100,
                    base_weight,
                    adjusted,
                )
            elif hit_rate > self._config.weight_boost_threshold:
                # Outperforming: boost by 25% (capped at 2x base)
                max_weight = base_weight * self._config.max_weight_multiplier
                adjusted = min(
                    base_weight * (1.0 + self._config.weight_boost_factor),
                    max_weight,
                )
                new_weights[source_id] = adjusted
                logger.info(
                    "Source '%s' outperforming (hit_rate=%.1f%% > %.1f%%). "
                    "Weight boosted: %.4f -> %.4f",
                    source_id,
                    hit_rate * 100,
                    self._config.weight_boost_threshold * 100,
                    base_weight,
                    adjusted,
                )
            else:
                new_weights[source_id] = base_weight

        # Normalize weights to sum to 1.0
        total = sum(new_weights.values())
        if total > 0:
            self._effective_weights = {
                k: v / total for k, v in new_weights.items()
            }
        else:
            self._effective_weights = dict(base_weights)

        # Update the config's signal_weights for this cycle
        # (without triggering validation since we normalize)
        self._config.signal_weights = self._effective_weights

    async def _get_portfolio(self) -> PortfolioSnapshot:
        """Get current portfolio snapshot.

        Uses the provided portfolio_fn if available, otherwise
        returns a default snapshot.
        """
        if self._portfolio_fn is not None:
            try:
                return await self._portfolio_fn()
            except Exception as e:
                logger.error("Failed to get portfolio snapshot: %s", e)

        # Default: assume some reasonable values for advisory mode
        return PortfolioSnapshot(
            eth_balance=0.0,
            usdc_balance=0.0,
            eth_price_usd=0.0,
            total_value_usd=0.0,
            exposure_pct=50.0,
        )

    async def _write_decision_output(self, decision: DecisionOutput) -> None:
        """Write Decision_Output to logs/ai_agent_decision.json.

        Requirement 7.2: Write decision for consumption by execution layer.
        """
        try:
            _DECISION_OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
            output = {
                "action": decision.action.value,
                "confidence": decision.confidence,
                "composite_score": decision.composite_score,
                "recommended_size": decision.recommended_size,
                "recommended_size_usd": decision.recommended_size_usd,
                "reasoning": decision.reasoning,
                "timestamp": decision.timestamp,
                "decision_id": decision.decision_id,
                "suppressed_by": decision.suppressed_by,
            }
            with open(_DECISION_OUTPUT_PATH, "w", encoding="utf-8") as f:
                json.dump(output, f, indent=2)
        except OSError as e:
            logger.error("Failed to write decision output: %s", e)

    def _write_log_entry(
        self,
        decision: DecisionOutput,
        bundle: SignalBundle,
        score: Any,
    ) -> None:
        """Write structured log entry to logs/ai_agent_log.jsonl.

        Requirement 8.2: Every evaluation cycle gets a JSONL log entry.
        """
        try:
            _LOG_OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)

            # Build signal values dict
            signal_values = {}
            for source_id, signal in bundle.signals.items():
                signal_values[source_id] = {
                    "direction": signal.direction.value,
                    "strength": signal.strength,
                    "timeframe": signal.timeframe,
                    "available": signal.available,
                }

            entry = {
                "timestamp": decision.timestamp,
                "evaluation_count": self._state.evaluation_count,
                "signals": signal_values,
                "unavailable_sources": bundle.unavailable_sources,
                "composite_score": decision.composite_score,
                "confidence": decision.confidence,
                "action": decision.action.value,
                "recommended_size": decision.recommended_size,
                "reasoning": decision.reasoning,
                "decision_id": decision.decision_id,
                "suppressed_by": decision.suppressed_by,
                "mode": self._mode,
                "score_breakdown": {
                    "raw_weighted_sum": score.raw_weighted_sum,
                    "confluence_bonus": score.confluence_bonus,
                    "regime_bias": score.regime_bias,
                    "conflict_penalty": score.conflict_penalty,
                    "per_source_contribution": score.per_source_contribution,
                },
            }

            with open(_LOG_OUTPUT_PATH, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        except OSError as e:
            logger.error("Failed to write log entry: %s", e)

    async def _send_decision_notification(
        self,
        decision: DecisionOutput,
        portfolio: PortfolioSnapshot,
    ) -> None:
        """Send Telegram notification for high-confidence buy/sell decisions.

        Requirement 8.1: Notify when confidence > 0.7 for buy/sell.
        Advisory mode threshold is 0.8 per Requirement 7.4.
        """
        if decision.action == TradeAction.HOLD:
            return

        # Determine notification threshold based on mode
        threshold = 0.8 if self._mode == "advisory" else 0.7

        if decision.confidence <= threshold:
            return

        try:
            message = (
                f"🤖 [AI Agent - {self._mode.upper()}]\n"
                f"Action: {decision.action.value.upper()}\n"
                f"Confidence: {decision.confidence:.1%}\n"
                f"Size: {decision.recommended_size:.1f}% "
                f"(~${decision.recommended_size_usd:.2f})\n"
                f"ETH Price: ${portfolio.eth_price_usd:.2f}\n"
                f"Score: {decision.composite_score:.3f}\n"
                f"Reason: {decision.reasoning[:200]}"
            )
            await self._telegram_send(message)
        except Exception as e:
            logger.warning("Failed to send decision notification: %s", e)

    async def _send_startup_notification(self) -> None:
        """Send startup notification with config summary.

        Requirement 8.5: Notify on startup with mode, thresholds, active sources.
        """
        try:
            sources = list(self._adapters.keys()) or list(
                self._config.signal_weights.keys()
            )
            message = (
                f"🚀 [AI Agent] Started\n"
                f"Mode: {self._mode}\n"
                f"Interval: {self._config.eval_interval_sec}s\n"
                f"Buy threshold: {self._config.buy_threshold}\n"
                f"Sell threshold: {self._config.sell_threshold}\n"
                f"Active sources: {', '.join(sources)}"
            )
            await self._telegram_send(message)
        except Exception as e:
            logger.warning("Failed to send startup notification: %s", e)

    async def _handle_all_unavailable(self) -> None:
        """Handle 3 consecutive all-unavailable cycles.

        Requirement 8.3: Send critical alert and pause evaluation.
        """
        self._is_paused = True
        logger.critical(
            "All signal sources unavailable for %d consecutive cycles. "
            "Pausing evaluation until recovery.",
            _MAX_CONSECUTIVE_UNAVAILABLE,
        )

        try:
            await self._telegram_send(
                f"🚨 [AI Agent] CRITICAL: All signal sources unavailable "
                f"for {_MAX_CONSECUTIVE_UNAVAILABLE} consecutive cycles.\n"
                f"Agent PAUSED until at least one source recovers."
            )
        except Exception as e:
            logger.warning("Failed to send critical alert: %s", e)

    async def _check_recovery(self) -> None:
        """Check if any signal source has recovered (for unpausing).

        Attempts a quick signal collection to see if any source responds.
        """
        bundle = await self._aggregator.collect(timeout_sec=5.0)
        if len(bundle.signals) > 0:
            self._is_paused = False
            self._state.consecutive_unavailable_cycles = 0
            logger.info(
                "Signal source recovered. Resuming evaluation. "
                "Available sources: %s",
                list(bundle.signals.keys()),
            )
            try:
                await self._telegram_send(
                    f"✅ [AI Agent] Signal source recovered. "
                    f"Resuming evaluation.\n"
                    f"Available: {', '.join(bundle.signals.keys())}"
                )
            except Exception as e:
                logger.warning("Failed to send recovery notification: %s", e)
