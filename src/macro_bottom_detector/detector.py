"""MacroDetector orchestrator — parallel macro bottom evaluation for all assets.

Coordinates data fetching, signal analysis, confluence scoring, and alert
decisions for all configured assets. Uses asyncio.gather for parallel
evaluation.
"""

from __future__ import annotations

import asyncio
import logging
import time

import aiohttp

from src.bottom_detector.fetchers.binance_candles import BinanceCandleFetcher
from src.bottom_detector.fetchers.funding_rate import FundingRateFetcher
from src.macro_bottom_detector.analyzers.ath_drawdown import analyze_ath_drawdown
from src.macro_bottom_detector.analyzers.funding_trend import analyze_funding_trend
from src.macro_bottom_detector.analyzers.ma200_distance import analyze_ma200_distance
from src.macro_bottom_detector.analyzers.volatility_compression import (
    analyze_volatility_compression,
)
from src.macro_bottom_detector.analyzers.weekly_rsi import analyze_weekly_rsi
from src.macro_bottom_detector.config import MacroConfig
from src.macro_bottom_detector.models import (
    AssetMacroResult,
    MacroState,
)
from src.macro_bottom_detector.scorer import compute_macro_confluence
from src.macro_bottom_detector.state_store import load_macro_state, save_macro_state

logger = logging.getLogger(__name__)


class MacroDetector:
    """Orchestrates parallel macro bottom evaluation for all configured assets.

    Parameters
    ----------
    config : MacroConfig
        Macro detector configuration.
    """

    def __init__(self, config: MacroConfig) -> None:
        self._config = config
        self._assets = config.parse_assets()
        self._states: dict[str, MacroState] = {}
        self._load_states()

    @property
    def assets(self) -> list[str]:
        """List of configured asset symbols."""
        return self._assets

    @property
    def states(self) -> dict[str, MacroState]:
        """Per-asset state dict."""
        return self._states

    async def evaluate_all(
        self, session: aiohttp.ClientSession
    ) -> list[AssetMacroResult]:
        """Evaluate all assets concurrently using asyncio.gather.

        For each asset:
        1. Fetch daily candles (200, interval=1d)
        2. Fetch weekly candles (52, interval=1w)
        3. Fetch funding rates (limit=100)
        4. Run all 5 analyzers
        5. Compute confluence score
        6. Check threshold → update state

        Returns list of per-asset results.
        """
        eval_timestamp = int(time.time())
        coros = [
            self._evaluate_single(symbol, session, eval_timestamp)
            for symbol in self._assets
        ]
        raw_results = await asyncio.gather(*coros, return_exceptions=True)

        results: list[AssetMacroResult] = []
        for i, raw in enumerate(raw_results):
            if isinstance(raw, BaseException):
                symbol = self._assets[i]
                logger.error("Macro eval for %s raised: %s", symbol, raw)
                results.append(
                    AssetMacroResult(symbol=symbol, result=None, error=str(raw))
                )
            else:
                results.append(raw)

        # Log summary
        success = sum(1 for r in results if r.success)
        failed = len(results) - success
        logger.info(
            "Macro evaluation: %d/%d succeeded, %d failed",
            success,
            len(results),
            failed,
        )

        return results

    async def _evaluate_single(
        self,
        symbol: str,
        session: aiohttp.ClientSession,
        eval_timestamp: int,
    ) -> AssetMacroResult:
        """Evaluate a single asset. Fetches data, runs analyzers, scores."""
        # Fetch data (failures return None, don't crash)
        daily_fetcher = BinanceCandleFetcher(symbol, limit=200, interval="1d")
        weekly_fetcher = BinanceCandleFetcher(symbol, limit=52, interval="1w")
        funding_fetcher = FundingRateFetcher(
            symbol=f"{symbol}USDT", limit=100
        )

        daily_candles, weekly_candles, funding_rates = await asyncio.gather(
            daily_fetcher.fetch(session),
            weekly_fetcher.fetch(session),
            funding_fetcher.fetch(session),
            return_exceptions=True,
        )

        # Handle exceptions from gather
        if isinstance(daily_candles, BaseException):
            logger.warning("Daily candle fetch failed for %s: %s", symbol, daily_candles)
            daily_candles = None
        if isinstance(weekly_candles, BaseException):
            logger.warning("Weekly candle fetch failed for %s: %s", symbol, weekly_candles)
            weekly_candles = None
        if isinstance(funding_rates, BaseException):
            logger.warning("Funding rate fetch failed for %s: %s", symbol, funding_rates)
            funding_rates = None

        # Run analyzers (each handles None/insufficient data gracefully)
        signals = {}

        signals["ma200_distance"] = analyze_ma200_distance(
            daily_candles or [],
            max_distance=self._config.ma200_max_distance,
        )
        signals["weekly_rsi"] = analyze_weekly_rsi(
            weekly_candles or [],
            threshold=self._config.weekly_rsi_threshold,
            extreme=self._config.weekly_rsi_extreme,
        )
        signals["volatility_compression"] = analyze_volatility_compression(
            daily_candles or [],
            percentile_threshold=self._config.vol_percentile_threshold,
        )
        signals["funding_trend"] = analyze_funding_trend(
            funding_rates or [],
            threshold=self._config.funding_threshold,
            extreme=self._config.funding_extreme,
        )
        signals["ath_drawdown"] = analyze_ath_drawdown(
            daily_candles or [],
            drawdown_min=self._config.ath_drawdown_min,
            drawdown_max=self._config.ath_drawdown_max,
        )

        # Compute confluence
        weights = {
            "ma200_distance": self._config.weight_ma200,
            "weekly_rsi": self._config.weight_weekly_rsi,
            "volatility_compression": self._config.weight_volatility,
            "funding_trend": self._config.weight_funding,
            "ath_drawdown": self._config.weight_ath_drawdown,
        }
        confluence = compute_macro_confluence(signals, weights)

        # Update state
        state = self._states[symbol]
        state.last_eval_ts = eval_timestamp
        state.score = confluence.score
        state.signal_available = confluence.signal_available
        state.signal_strengths = confluence.signal_strengths
        state.is_macro_bottom = (
            confluence.score >= self._config.confluence_threshold
        )

        return AssetMacroResult(symbol=symbol, result=confluence, error=None)

    def should_alert(self, symbol: str, eval_timestamp: int) -> bool:
        """Check if an alert should fire for this asset.

        Returns True if:
        1. Score >= confluence_threshold (is_macro_bottom)
        2. Cooldown has elapsed (>= 30 days since last_alert_ts, or no prior alert)
        """
        state = self._states[symbol]
        if not state.is_macro_bottom:
            return False
        if state.last_alert_ts is None:
            return True
        elapsed_days = (eval_timestamp - state.last_alert_ts) / 86400
        return elapsed_days >= self._config.alert_cooldown_days

    def record_alert(self, symbol: str, eval_timestamp: int) -> None:
        """Record that an alert was sent for this asset."""
        self._states[symbol].last_alert_ts = eval_timestamp

    def persist_states(self) -> None:
        """Persist all asset states independently."""
        for symbol in self._assets:
            try:
                save_macro_state(self._states[symbol], symbol)
            except Exception as e:
                logger.warning(
                    "Failed to persist macro state for %s: %s", symbol, e
                )

    def _load_states(self) -> None:
        """Load persisted state for each asset."""
        for symbol in self._assets:
            self._states[symbol] = load_macro_state(symbol) or MacroState()
