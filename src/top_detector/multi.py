"""Multi-Asset Top Detector orchestrator and helpers.

Extends the single-asset Top Detector to evaluate multiple cryptocurrency
assets in parallel using the same confluence-based signal system for
detecting overbought/overextended conditions.

Mirrors the architecture of ``src/bottom_detector/multi.py`` but adapted
for top detection (no exchange flow fetcher, inverted signal logic).
"""

from __future__ import annotations

import asyncio
import logging
import sys
import time
from dataclasses import dataclass

import aiohttp

from src.bottom_detector.fetchers.binance_candles import BinanceCandleFetcher
from src.bottom_detector.fetchers.funding_rate import FundingRateFetcher
from src.top_detector.config import TopDetectorSettings
from src.top_detector.detector import TopDetector
from src.top_detector.models import ConfluenceResult, TopDetectorState
from src.top_detector.state_store import load_state, save_state

logger = logging.getLogger(__name__)

DEFAULT_ASSETS: list[str] = [
    "ETH", "BTC", "SOL", "XRP", "DOGE", "XLM",
    "AVAX", "NEAR", "SUI", "LTC", "TRX",
]


def parse_asset_list(raw: str | None) -> list[str]:
    """Parse and validate the TOP_MULTI_ASSETS environment variable.

    Parameters
    ----------
    raw : str | None
        Raw env var value (comma-separated symbols), or None if unset.

    Returns
    -------
    list[str]
        List of uppercase, stripped, validated ticker symbols.

    Raises
    ------
    SystemExit
        If any symbol contains non-alphanumeric characters after stripping.
    """
    if raw is None or raw.strip() == "":
        return DEFAULT_ASSETS

    tokens = raw.split(",")
    symbols = [t.strip().upper() for t in tokens]
    symbols = [s for s in symbols if s]

    for symbol in symbols:
        if not symbol.isalnum():
            print(
                f"Error: invalid symbol '{symbol}' — "
                "symbols must contain only alphanumeric characters.",
                file=sys.stderr,
            )
            sys.exit(1)

    return symbols


@dataclass
class AssetResult:
    """Result of evaluating a single asset for top detection."""

    symbol: str
    confluence_result: ConfluenceResult | None
    error: str | None = None

    @property
    def success(self) -> bool:
        """Return True if evaluation succeeded (has a confluence result)."""
        return self.confluence_result is not None


class MultiAssetTopDetector:
    """Orchestrates parallel evaluation of multiple assets for top detection.

    Parameters
    ----------
    config : TopDetectorSettings
        Shared configuration for all assets.
    assets : list[str]
        List of asset ticker symbols to evaluate.
    """

    def __init__(
        self,
        config: TopDetectorSettings,
        assets: list[str],
    ) -> None:
        self._config = config
        self._assets = assets
        self._funding_fetchers: dict[str, FundingRateFetcher] = {
            symbol: FundingRateFetcher(symbol=f"{symbol}USDT")
            for symbol in assets
        }
        self._states: dict[str, TopDetectorState] = {}
        self._load_states()

    @property
    def assets(self) -> list[str]:
        """Return the list of configured asset symbols."""
        return list(self._assets)

    @property
    def states(self) -> dict[str, TopDetectorState]:
        """Return the per-asset detector states."""
        return self._states

    def _load_states(self) -> None:
        """Load persisted state for each asset."""
        for symbol in self._assets:
            self._states[symbol] = load_state(symbol)

    async def evaluate_all(
        self, session: aiohttp.ClientSession
    ) -> list[AssetResult]:
        """Evaluate all assets concurrently for top detection signals.

        Uses asyncio.gather(return_exceptions=True) so one failure
        does not cancel other evaluations.

        Parameters
        ----------
        session : aiohttp.ClientSession
            Shared HTTP session for all fetches.

        Returns
        -------
        list[AssetResult]
            Results for each asset (success or error).
        """
        eval_timestamp = int(time.time())

        # Create one coroutine per asset
        coros = [
            self._evaluate_single(
                symbol=symbol,
                session=session,
                eval_timestamp=eval_timestamp,
            )
            for symbol in self._assets
        ]

        raw_results = await asyncio.gather(*coros, return_exceptions=True)

        # Convert exceptions to AssetResult with error
        results: list[AssetResult] = []
        for i, raw in enumerate(raw_results):
            if isinstance(raw, BaseException):
                symbol = self._assets[i]
                logger.error(
                    "Asset %s evaluation raised exception: %s", symbol, raw
                )
                results.append(
                    AssetResult(symbol=symbol, confluence_result=None, error=str(raw))
                )
            else:
                results.append(raw)

        # Log summary
        success_count = sum(1 for r in results if r.success)
        fail_count = len(results) - success_count
        total = len(results)

        if fail_count > 0:
            failed_details = [
                f"{r.symbol}: {r.error}" for r in results if not r.success
            ]
            logger.info(
                "Multi-asset top evaluation: %d/%d succeeded, %d failed [%s]",
                success_count,
                total,
                fail_count,
                ", ".join(failed_details),
            )
        else:
            logger.info(
                "Multi-asset top evaluation: %d/%d succeeded, 0 failed",
                success_count,
                total,
            )

        return results

    async def _evaluate_single(
        self,
        symbol: str,
        session: aiohttp.ClientSession,
        eval_timestamp: int,
    ) -> AssetResult:
        """Evaluate a single asset for top detection signals.

        Parameters
        ----------
        symbol : str
            Asset ticker (e.g., "BTC", "SOL").
        session : aiohttp.ClientSession
            Shared HTTP session.
        eval_timestamp : int
            Unix timestamp of the evaluation moment.

        Returns
        -------
        AssetResult
            Result with confluence score or error description.
        """
        # Fetch 4H candles
        candle_fetcher = BinanceCandleFetcher(symbol)
        candles = await candle_fetcher.fetch(session)
        if candles is None:
            logger.warning(
                "Candle fetch failed for %s — skipping top evaluation.", symbol
            )
            return AssetResult(
                symbol=symbol, confluence_result=None, error="candle_fetch_failed"
            )

        # Fetch funding rates
        funding_rates = await self._funding_fetchers[symbol].fetch(session)
        if funding_rates is None:
            logger.warning(
                "Funding rate fetch failed for %s — skipping top evaluation.", symbol
            )
            return AssetResult(
                symbol=symbol, confluence_result=None, error="funding_fetch_failed"
            )

        # Run detector evaluation
        detector = TopDetector(self._config, self._states[symbol])
        result = detector.evaluate(
            candles_4h=candles,
            funding_rates=funding_rates,
            eval_timestamp=eval_timestamp,
        )

        return AssetResult(symbol=symbol, confluence_result=result, error=None)

    def persist_states(self) -> None:
        """Persist state for each asset independently.

        Catches errors per-asset so that a failure to save one asset's
        state does not prevent saving others.
        """
        for symbol in self._assets:
            try:
                save_state(self._states[symbol], symbol)
            except Exception as e:
                logger.warning("Failed to persist state for %s: %s", symbol, e)
