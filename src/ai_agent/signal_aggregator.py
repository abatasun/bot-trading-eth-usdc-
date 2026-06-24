"""Signal Aggregator for the Trading Decision Agent.

Collects signals from all registered adapters, handles timeouts and
failures gracefully, uses last-known-good values for unavailable sources,
and emits a consolidated SignalBundle for downstream scoring.

Requirements covered: 1.1, 1.3, 1.4, 1.5, 1.6
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Optional

from src.ai_agent.models import AgentConfig, NormalizedSignal, SignalBundle
from src.ai_agent.signal_adapters import SignalAdapter

logger = logging.getLogger("ai_agent.aggregator")

# Maximum age (in seconds) for a last-known-good signal to be considered valid.
_MAX_SIGNAL_AGE_SEC = 3600  # 1 hour


class SignalAggregator:
    """Collect and normalize signals from all registered sources.

    The aggregator calls each adapter's fetch() method concurrently with
    a configurable timeout. On timeout or error, it marks the source as
    unavailable and falls back to the last-known-good signal if it is
    less than 1 hour old. Sources with no valid signal at all are excluded
    from the bundle and listed in unavailable_sources.
    """

    def __init__(
        self,
        adapters: dict[str, SignalAdapter],
        config: AgentConfig,
    ) -> None:
        """Initialize the aggregator.

        Parameters
        ----------
        adapters : dict[str, SignalAdapter]
            Mapping of source_id -> adapter instance.
        config : AgentConfig
            Agent configuration (used for signal weights).
        """
        self._adapters = adapters
        self._config = config
        # Cache of last successfully fetched signals per source
        self._last_known_good: dict[str, NormalizedSignal] = {}

    @property
    def config(self) -> AgentConfig:
        """Current agent configuration."""
        return self._config

    @config.setter
    def config(self, value: AgentConfig) -> None:
        """Update the agent configuration (e.g. after hot-reload)."""
        self._config = value

    async def collect(self, timeout_sec: float = 5.0) -> SignalBundle:
        """Collect latest signal from each source with timeout.

        Fetches all adapters concurrently. For each adapter:
        - On success: stores the signal as last-known-good and includes it.
        - On timeout/error: marks unavailable, uses last-known-good if < 1h old.
        - If no valid signal exists: excludes from bundle entirely.

        Parameters
        ----------
        timeout_sec : float
            Maximum time (seconds) to wait for each adapter. Default 5.0.

        Returns
        -------
        SignalBundle
            Consolidated bundle with all available signals and list of
            unavailable sources.
        """
        now = int(time.time())
        signals: dict[str, NormalizedSignal] = {}
        unavailable_sources: list[str] = []

        # Launch all adapter fetches concurrently
        tasks: dict[str, asyncio.Task] = {}
        for source_id, adapter in self._adapters.items():
            tasks[source_id] = asyncio.create_task(
                self._fetch_with_timeout(adapter, timeout_sec)
            )

        # Await all tasks
        results: dict[str, Optional[NormalizedSignal]] = {}
        for source_id, task in tasks.items():
            try:
                results[source_id] = await task
            except Exception as e:
                logger.error(
                    "Unexpected error collecting signal from %s: %s",
                    source_id,
                    e,
                )
                results[source_id] = None

        # Process results
        for source_id, signal in results.items():
            if signal is not None:
                # Successful fetch — update cache and include
                self._last_known_good[source_id] = signal
                signals[source_id] = signal
            else:
                # Fetch failed — try last-known-good
                fallback = self._get_fallback(source_id, now)
                if fallback is not None:
                    # Use stale signal but mark as unavailable
                    fallback_copy = NormalizedSignal(
                        source=fallback.source,
                        direction=fallback.direction,
                        strength=fallback.strength,
                        timeframe=fallback.timeframe,
                        timestamp=fallback.timestamp,
                        raw_data=fallback.raw_data,
                        available=False,
                    )
                    signals[source_id] = fallback_copy
                    unavailable_sources.append(source_id)
                    logger.warning(
                        "Source %s unavailable, using last-known-good (age=%ds)",
                        source_id,
                        now - fallback.timestamp,
                    )
                else:
                    # No valid signal at all — exclude entirely
                    unavailable_sources.append(source_id)
                    logger.warning(
                        "Source %s excluded: no valid signal available",
                        source_id,
                    )

        return SignalBundle(
            signals=signals,
            collected_at=now,
            unavailable_sources=unavailable_sources,
        )

    def get_adjusted_weights(self, bundle: SignalBundle) -> dict[str, float]:
        """Compute proportionally adjusted weights for available signals.

        Sources that are excluded (not in bundle.signals) have their weight
        redistributed proportionally among the remaining sources.

        Parameters
        ----------
        bundle : SignalBundle
            The signal bundle from a collect() call.

        Returns
        -------
        dict[str, float]
            Adjusted weights for each source present in the bundle,
            summing to 1.0 (within floating-point tolerance).
        """
        base_weights = self._config.signal_weights

        # Only include sources that are present in the bundle
        active_weights: dict[str, float] = {}
        for source_id in bundle.signals:
            if source_id in base_weights:
                active_weights[source_id] = base_weights[source_id]

        if not active_weights:
            return {}

        # Proportional adjustment: normalize so they sum to 1.0
        total = sum(active_weights.values())
        if total <= 0:
            # Edge case: all weights are zero — distribute equally
            n = len(active_weights)
            return {sid: 1.0 / n for sid in active_weights}

        return {sid: w / total for sid, w in active_weights.items()}

    async def _fetch_with_timeout(
        self,
        adapter: SignalAdapter,
        timeout_sec: float,
    ) -> Optional[NormalizedSignal]:
        """Fetch a signal from an adapter with timeout protection.

        Parameters
        ----------
        adapter : SignalAdapter
            The adapter to fetch from.
        timeout_sec : float
            Maximum wait time in seconds.

        Returns
        -------
        NormalizedSignal or None
            The fetched signal, or None on timeout/error.
        """
        try:
            result = await asyncio.wait_for(
                adapter.fetch(),
                timeout=timeout_sec,
            )
            return result
        except asyncio.TimeoutError:
            logger.warning(
                "Adapter %s timed out after %.1fs",
                getattr(adapter, "source_id", "unknown"),
                timeout_sec,
            )
            return None
        except Exception as e:
            logger.error(
                "Adapter %s fetch error: %s",
                getattr(adapter, "source_id", "unknown"),
                e,
            )
            return None

    def _get_fallback(
        self,
        source_id: str,
        now: int,
    ) -> Optional[NormalizedSignal]:
        """Get last-known-good signal if it's less than 1 hour old.

        Parameters
        ----------
        source_id : str
            The source identifier.
        now : int
            Current UTC epoch seconds.

        Returns
        -------
        NormalizedSignal or None
            The cached signal if valid, None otherwise.
        """
        cached = self._last_known_good.get(source_id)
        if cached is None:
            return None

        age = now - cached.timestamp
        if age > _MAX_SIGNAL_AGE_SEC:
            logger.info(
                "Last-known-good for %s is too old (%ds > %ds), discarding",
                source_id,
                age,
                _MAX_SIGNAL_AGE_SEC,
            )
            return None

        return cached
