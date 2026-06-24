"""Bottom Detector Agent module — autonomous bottom detection agent publishing signals.

Wraps existing `src/bottom_detector` and `src/macro_bottom_detector` logic as an
independent agent that produces SignalPayload on detection cycles.

Conforms to the AgentProcess protocol defined in coordinator.py:
- agent_id property
- start() / stop() async methods
- heartbeat() async method
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any

import aiohttp

from src.bottom_detector.config import BottomDetectorSettings
from src.bottom_detector.detector import BottomDetector
from src.bottom_detector.fetchers.binance_candles import BinanceCandleFetcher
from src.bottom_detector.fetchers.exchange_flow import ExchangeFlowFetcher
from src.bottom_detector.fetchers.funding_rate import FundingRateFetcher
from src.bottom_detector.models import DetectorState
from src.bottom_detector.state_store import load_state, save_state
from src.macro_bottom_detector.config import MacroConfig
from src.macro_bottom_detector.detector import MacroDetector
from src.mcp_agent.models import SignalPayload

logger = logging.getLogger(__name__)

# Default detection cycle interval in seconds (5 minutes)
DEFAULT_CYCLE_INTERVAL: float = 300.0

# Default asset for the single-asset bottom detector
DEFAULT_ASSET: str = "ETH"

# Default asset pair for signal payloads
DEFAULT_ASSET_PAIR: str = "ETH/USDC"


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass
class BottomAgentConfig:
    """Configuration for the BottomDetectorAgent."""

    # Detection cycle interval in seconds
    cycle_interval: float = DEFAULT_CYCLE_INTERVAL

    # Primary asset for single-asset bottom detector
    asset: str = DEFAULT_ASSET

    # Asset pair for signal payloads
    asset_pair: str = DEFAULT_ASSET_PAIR

    # Whether to run macro detector alongside single-asset detector
    enable_macro: bool = True

    # Timeframe reported in signal payloads
    timeframe: str = "4h"


# ---------------------------------------------------------------------------
# Detector state container (returned by get_current_state)
# ---------------------------------------------------------------------------


@dataclass
class BottomDetectorState:
    """Snapshot of the bottom detector agent's current state."""

    is_running: bool = False
    last_cycle_ts: int | None = None
    single_asset_score: float = 0.0
    single_asset_buy_active: bool = False
    macro_scores: dict[str, float] = field(default_factory=dict)
    macro_bottom_flags: dict[str, bool] = field(default_factory=dict)
    cycle_count: int = 0
    last_error: str | None = None


# ---------------------------------------------------------------------------
# BottomDetectorAgent implementation
# ---------------------------------------------------------------------------


class BottomDetectorAgent:
    """Autonomous bottom detection agent publishing signals.

    Wraps the existing BottomDetector (single-asset, 4h candles) and
    MacroDetector (multi-asset, daily/weekly) into an independent agent
    that conforms to the AgentProcess protocol.

    The agent runs a periodic detection cycle:
    1. Fetches market data (candles, funding rates, exchange flows)
    2. Runs the single-asset BottomDetector evaluation
    3. Optionally runs the MacroDetector evaluation
    4. Produces a SignalPayload if a buy signal is detected

    Parameters
    ----------
    config : BottomAgentConfig
        Agent-level configuration (cycle interval, asset, etc.).
    bottom_config : BottomDetectorSettings | None
        Configuration for the single-asset bottom detector.
        If None, loads from environment.
    macro_config : MacroConfig | None
        Configuration for the macro bottom detector.
        If None, loads from environment.
    """

    def __init__(
        self,
        config: BottomAgentConfig | None = None,
        bottom_config: BottomDetectorSettings | None = None,
        macro_config: MacroConfig | None = None,
    ) -> None:
        self._config = config or BottomAgentConfig()
        self._bottom_config = bottom_config
        self._macro_config = macro_config

        # Internal state
        self._running: bool = False
        self._cycle_task: asyncio.Task[None] | None = None
        self._state = BottomDetectorState()
        self._last_heartbeat_ts: int = 0

        # Detectors (initialized on start)
        self._bottom_detector: BottomDetector | None = None
        self._macro_detector: MacroDetector | None = None

        # Signal callback (set by coordinator)
        self._signal_callback: Any = None

    # ------------------------------------------------------------------
    # AgentProcess protocol
    # ------------------------------------------------------------------

    @property
    def agent_id(self) -> str:
        """Unique identifier for this agent."""
        return "bottom_detector"

    async def start(self) -> None:
        """Start the bottom detector agent.

        Initializes detectors, loads persisted state, and begins the
        periodic detection cycle loop.
        """
        if self._running:
            logger.warning("BottomDetectorAgent already running")
            return

        logger.info("Starting BottomDetectorAgent")

        # Initialize configurations (load from env if not provided)
        if self._bottom_config is None:
            self._bottom_config = BottomDetectorSettings()
        if self._macro_config is None and self._config.enable_macro:
            self._macro_config = MacroConfig()

        # Load persisted state for single-asset detector
        persisted_state = load_state()
        detector_state = persisted_state or DetectorState()

        # Initialize single-asset bottom detector
        self._bottom_detector = BottomDetector(
            config=self._bottom_config,
            state=detector_state,
        )

        # Initialize macro detector if enabled
        if self._config.enable_macro and self._macro_config is not None:
            self._macro_detector = MacroDetector(config=self._macro_config)

        self._running = True
        self._last_heartbeat_ts = int(time.time() * 1000)
        self._state.is_running = True

        # Start the detection cycle loop
        self._cycle_task = asyncio.create_task(
            self._detection_loop(), name="bottom_detector_cycle"
        )

        logger.info("BottomDetectorAgent started successfully")

    async def stop(self) -> None:
        """Stop the bottom detector agent gracefully.

        Cancels the detection cycle loop and persists state.
        """
        logger.info("Stopping BottomDetectorAgent")
        self._running = False
        self._state.is_running = False

        # Cancel the detection loop
        if self._cycle_task and not self._cycle_task.done():
            self._cycle_task.cancel()
            try:
                await self._cycle_task
            except asyncio.CancelledError:
                pass
            self._cycle_task = None

        # Persist state
        if self._bottom_detector is not None:
            save_state(self._bottom_detector.state)

        if self._macro_detector is not None:
            self._macro_detector.persist_states()

        logger.info("BottomDetectorAgent stopped")

    async def heartbeat(self) -> dict[str, Any]:
        """Respond to coordinator health check ping.

        Returns a dict with agent status information.
        """
        self._last_heartbeat_ts = int(time.time() * 1000)
        return {
            "agent_id": self.agent_id,
            "status": "running" if self._running else "stopped",
            "last_cycle_ts": self._state.last_cycle_ts,
            "cycle_count": self._state.cycle_count,
            "single_asset_score": self._state.single_asset_score,
            "timestamp": self._last_heartbeat_ts,
        }

    # ------------------------------------------------------------------
    # Signal callback registration
    # ------------------------------------------------------------------

    def set_signal_callback(self, callback: Any) -> None:
        """Register a callback for publishing signals to the coordinator.

        The callback should accept a SignalPayload and the source agent_id.
        Typically this is coordinator.route_signal.
        """
        self._signal_callback = callback

    # ------------------------------------------------------------------
    # Detection cycle
    # ------------------------------------------------------------------

    async def run_detection_cycle(self) -> SignalPayload | None:
        """Run a single detection cycle producing a SignalPayload.

        Steps:
        1. Fetch market data (4h candles, funding rates, exchange flows)
        2. Run single-asset BottomDetector evaluation
        3. Optionally run MacroDetector evaluation
        4. Combine results into a SignalPayload if buy signal detected

        Returns
        -------
        SignalPayload | None
            A signal payload if a buy signal is detected, None otherwise.
        """
        eval_timestamp = int(time.time())

        try:
            async with aiohttp.ClientSession() as session:
                # --- Fetch data for single-asset detector ---
                candles_4h = await self._fetch_candles(session)
                funding_rates = await self._fetch_funding_rates()
                exchange_flows = await self._fetch_exchange_flows()

                # --- Run single-asset evaluation ---
                result = self._bottom_detector.evaluate(
                    candles_4h=candles_4h or [],
                    funding_rates=funding_rates,
                    exchange_flows=exchange_flows,
                    eval_timestamp=eval_timestamp,
                )

                # Update agent state
                self._state.single_asset_score = result.score
                self._state.single_asset_buy_active = (
                    self._bottom_detector.should_buy(result)
                )
                self._state.last_cycle_ts = eval_timestamp
                self._state.cycle_count += 1
                self._state.last_error = None

                # --- Run macro evaluation if enabled ---
                if self._macro_detector is not None:
                    await self._run_macro_evaluation(session)

                # Persist single-asset state
                save_state(self._bottom_detector.state)

                # --- Produce signal if buy is active ---
                if self._state.single_asset_buy_active:
                    signal = self._build_signal_payload(result, eval_timestamp)
                    return signal

                # Check macro signals for any asset in macro bottom
                macro_signal = self._check_macro_signals(eval_timestamp)
                if macro_signal is not None:
                    return macro_signal

                return None

        except Exception as e:
            self._state.last_error = str(e)[:256]
            logger.error(
                "Detection cycle failed: %s", e, exc_info=True
            )
            return None

    async def get_current_state(self) -> BottomDetectorState:
        """Return the current detector state snapshot.

        Returns
        -------
        BottomDetectorState
            A snapshot of the agent's current state including scores,
            flags, and cycle information.
        """
        return BottomDetectorState(
            is_running=self._running,
            last_cycle_ts=self._state.last_cycle_ts,
            single_asset_score=self._state.single_asset_score,
            single_asset_buy_active=self._state.single_asset_buy_active,
            macro_scores=dict(self._state.macro_scores),
            macro_bottom_flags=dict(self._state.macro_bottom_flags),
            cycle_count=self._state.cycle_count,
            last_error=self._state.last_error,
        )

    # ------------------------------------------------------------------
    # Private: Detection loop
    # ------------------------------------------------------------------

    async def _detection_loop(self) -> None:
        """Periodic detection cycle loop.

        Runs run_detection_cycle() at the configured interval and
        publishes any resulting signals to the coordinator.
        """
        logger.info(
            "Detection loop started (interval: %.0fs)",
            self._config.cycle_interval,
        )

        while self._running:
            try:
                signal = await self.run_detection_cycle()

                # Publish signal if produced
                if signal is not None and self._signal_callback is not None:
                    try:
                        await self._signal_callback(signal, self.agent_id)
                    except Exception as e:
                        logger.error(
                            "Failed to publish signal: %s", e
                        )

                # Wait for next cycle
                await asyncio.sleep(self._config.cycle_interval)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error("Detection loop error: %s", e, exc_info=True)
                # Wait before retrying to avoid tight error loops
                await asyncio.sleep(self._config.cycle_interval)

    # ------------------------------------------------------------------
    # Private: Data fetching
    # ------------------------------------------------------------------

    async def _fetch_candles(
        self, session: aiohttp.ClientSession
    ) -> list[dict] | None:
        """Fetch 4h candles for the configured asset."""
        fetcher = BinanceCandleFetcher(
            symbol=self._config.asset, limit=200, interval="4h"
        )
        try:
            return await fetcher.fetch(session)
        except Exception as e:
            logger.warning("Candle fetch failed: %s", e)
            return None

    async def _fetch_funding_rates(self) -> list | None:
        """Fetch funding rates for the configured asset."""
        fetcher = FundingRateFetcher(
            symbol=f"{self._config.asset}USDT", limit=100
        )
        try:
            return await fetcher.fetch()
        except Exception as e:
            logger.warning("Funding rate fetch failed: %s", e)
            return None

    async def _fetch_exchange_flows(self) -> list | None:
        """Fetch exchange flow data."""
        api_url = self._bottom_config.flow_api if self._bottom_config else ""
        if not api_url:
            return None

        fetcher = ExchangeFlowFetcher(api_url=api_url)
        try:
            return await fetcher.fetch()
        except Exception as e:
            logger.warning("Exchange flow fetch failed: %s", e)
            return None

    # ------------------------------------------------------------------
    # Private: Macro evaluation
    # ------------------------------------------------------------------

    async def _run_macro_evaluation(
        self, session: aiohttp.ClientSession
    ) -> None:
        """Run the macro detector evaluation and update state."""
        if self._macro_detector is None:
            return

        try:
            results = await self._macro_detector.evaluate_all(session)

            # Update macro state in agent state
            for result in results:
                if result.success and result.result is not None:
                    self._state.macro_scores[result.symbol] = result.result.score
                    state = self._macro_detector.states.get(result.symbol)
                    if state is not None:
                        self._state.macro_bottom_flags[result.symbol] = (
                            state.is_macro_bottom
                        )

            # Persist macro states
            self._macro_detector.persist_states()

        except Exception as e:
            logger.warning("Macro evaluation failed: %s", e)

    # ------------------------------------------------------------------
    # Private: Signal construction
    # ------------------------------------------------------------------

    def _build_signal_payload(
        self, result: Any, eval_timestamp: int
    ) -> SignalPayload:
        """Build a SignalPayload from a single-asset detection result.

        Parameters
        ----------
        result : ConfluenceResult
            The confluence evaluation result.
        eval_timestamp : int
            Unix timestamp of the evaluation.

        Returns
        -------
        SignalPayload
            A buy signal with confidence based on the confluence score.
        """
        # Build indicators dict from signal strengths
        indicators: dict[str, float] = {}
        if hasattr(result, "signal_strengths"):
            for key, value in result.signal_strengths.items():
                # Truncate key to 32 chars as per SignalPayload constraint
                indicators[key[:32]] = float(value)

        # Add the overall confluence score
        indicators["confluence_score"] = result.score

        return SignalPayload(
            action="buy",
            confidence=min(max(result.score, 0.0), 1.0),
            source_agent=self.agent_id,
            timestamp=eval_timestamp * 1000,  # Convert to milliseconds
            asset_pair=self._config.asset_pair,
            timeframe=self._config.timeframe,
            indicators=indicators,
        )

    def _check_macro_signals(self, eval_timestamp: int) -> SignalPayload | None:
        """Check if any macro bottom signal should be published.

        Only publishes a signal for the primary asset (ETH by default)
        if it's in a macro bottom state.

        Returns
        -------
        SignalPayload | None
            A buy signal if the primary asset is in macro bottom, None otherwise.
        """
        primary_asset = self._config.asset.upper()

        if not self._state.macro_bottom_flags.get(primary_asset, False):
            return None

        macro_score = self._state.macro_scores.get(primary_asset, 0.0)

        # Only signal if macro score indicates meaningful confidence
        if macro_score < 0.5:
            return None

        indicators: dict[str, float] = {
            "macro_score": macro_score,
            "source": 1.0,  # 1.0 indicates macro source
        }

        # Add individual macro signal scores if available
        if self._macro_detector is not None:
            state = self._macro_detector.states.get(primary_asset)
            if state is not None and state.signal_strengths:
                for key, value in state.signal_strengths.items():
                    indicators[f"macro_{key[:26]}"] = float(value)

        return SignalPayload(
            action="buy",
            confidence=min(max(macro_score, 0.0), 1.0),
            source_agent=self.agent_id,
            timestamp=eval_timestamp * 1000,  # Convert to milliseconds
            asset_pair=self._config.asset_pair,
            timeframe="1d",  # Macro signals are daily timeframe
            indicators=indicators,
        )
