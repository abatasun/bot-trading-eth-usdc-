"""Multi-Asset Bottom Detector orchestrator and helpers.

Extends the single-asset ETH bottom detector to evaluate multiple
cryptocurrency assets in parallel using the same confluence-based
signal system.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import aiohttp

from src.bottom_detector.config import BottomDetectorSettings
from src.bottom_detector.detector import BottomDetector
from src.bottom_detector.fetchers.binance_candles import BinanceCandleFetcher
from src.bottom_detector.fetchers.exchange_flow import ExchangeFlowFetcher
from src.bottom_detector.fetchers.funding_rate import FundingRateFetcher
from src.bottom_detector.models import ConfluenceResult, DetectorState, FlowEntry
from src.bottom_detector.state_store import load_state, save_state

logger = logging.getLogger(__name__)

DEFAULT_ASSETS: list[str] = [
    "ETH", "BTC", "SOL", "XRP", "DOGE", "XLM",
    "AVAX", "NEAR", "SUI", "LTC", "TRX",
]


def state_path_for_symbol(symbol: str) -> Path:
    """Compute the state file path for a given asset symbol.

    Parameters
    ----------
    symbol : str
        Asset ticker (e.g., "BTC", "SOL").

    Returns
    -------
    Path
        Path object: logs/bottom_detector_state_{symbol_lower}.json
    """
    return Path(f"logs/bottom_detector_state_{symbol.lower()}.json")


def parse_asset_list(raw: str | None) -> list[str]:
    """Parse and validate the BOTTOM_MULTI_ASSETS environment variable.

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
    """Result of evaluating a single asset."""

    symbol: str
    confluence_result: ConfluenceResult | None
    error: str | None = None

    @property
    def success(self) -> bool:
        """Return True if evaluation succeeded (has a confluence result)."""
        return self.confluence_result is not None


class MultiAssetDetector:
    """Orchestrates parallel evaluation of multiple assets.

    Parameters
    ----------
    config : BottomDetectorSettings
        Shared configuration for all assets.
    assets : list[str]
        List of asset ticker symbols to evaluate.
    """

    def __init__(
        self,
        config: BottomDetectorSettings,
        assets: list[str],
    ) -> None:
        self._config = config
        self._assets = assets
        self._funding_fetchers: dict[str, FundingRateFetcher] = {
            symbol: FundingRateFetcher(symbol=f"{symbol}USDT")
            for symbol in assets
        }
        self._flow_fetcher = ExchangeFlowFetcher(api_url=config.flow_api)
        self._states: dict[str, DetectorState] = {}
        self._load_states()

    @property
    def assets(self) -> list[str]:
        """Return the list of configured asset symbols."""
        return list(self._assets)

    @property
    def states(self) -> dict[str, DetectorState]:
        """Return the per-asset detector states."""
        return self._states

    def _load_states(self) -> None:
        """Load persisted state for each asset."""
        for symbol in self._assets:
            path = state_path_for_symbol(symbol)
            self._states[symbol] = load_state(path) or DetectorState()

    async def evaluate_all(
        self, session: aiohttp.ClientSession
    ) -> list[AssetResult]:
        """Evaluate all assets concurrently.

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

        # Fetch exchange flows once for ETH (if ETH is in the asset list)
        exchange_flows: list[FlowEntry] | None = None
        if "ETH" in self._assets:
            exchange_flows = await self._flow_fetcher.fetch()

        # Create one coroutine per asset
        coros = [
            self._evaluate_single(
                symbol=symbol,
                session=session,
                exchange_flows=exchange_flows if symbol == "ETH" else None,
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
                "Multi-asset evaluation: %d/%d succeeded, %d failed [%s]",
                success_count,
                total,
                fail_count,
                ", ".join(failed_details),
            )
        else:
            logger.info(
                "Multi-asset evaluation: %d/%d succeeded, 0 failed",
                success_count,
                total,
            )

        return results

    async def _evaluate_single(
        self,
        symbol: str,
        session: aiohttp.ClientSession,
        exchange_flows: list[FlowEntry] | None,
        eval_timestamp: int,
    ) -> AssetResult:
        """Evaluate a single asset.

        Parameters
        ----------
        symbol : str
            Asset ticker (e.g., "BTC", "SOL").
        session : aiohttp.ClientSession
            Shared HTTP session.
        exchange_flows : list[FlowEntry] | None
            Exchange flow data (non-None only for ETH).
        eval_timestamp : int
            Unix timestamp of the evaluation moment.

        Returns
        -------
        AssetResult
            Result with confluence score or error description.
        """
        # Fetch candles
        candle_fetcher = BinanceCandleFetcher(symbol)
        candles = await candle_fetcher.fetch(session)
        if candles is None:
            return AssetResult(
                symbol=symbol, confluence_result=None, error="candle_fetch_failed"
            )

        # Fetch funding rates
        funding_rates = await self._funding_fetchers[symbol].fetch(session)

        # Run detector evaluation
        detector = BottomDetector(self._config, self._states[symbol])
        result = detector.evaluate(
            candles_4h=candles,
            funding_rates=funding_rates,
            exchange_flows=exchange_flows,
            eval_timestamp=eval_timestamp,
        )

        return AssetResult(symbol=symbol, confluence_result=result, error=None)

    def persist_states(self) -> None:
        """Persist state for each asset independently.

        Catches errors per-asset so that a failure to save one asset's
        state does not prevent saving others.
        """
        for symbol in self._assets:
            path = state_path_for_symbol(symbol)
            try:
                save_state(self._states[symbol], path)
            except Exception as e:
                logger.warning("Failed to persist state for %s: %s", symbol, e)


class MultiAssetNotifier:
    """Per-asset Telegram notification with deduplication.

    Wraps the notification logic to support multiple assets, each with
    independent deduplication state.

    Parameters
    ----------
    bot_token : str | None
        Telegram bot token.
    chat_id : str | None
        Telegram chat ID.
    """

    def __init__(self, bot_token: str | None, chat_id: str | None) -> None:
        self._token = (bot_token or "").strip()
        self._chat_id = (chat_id or "").strip()
        self._enabled = bool(self._token and self._chat_id)
        self._notified: dict[str, bool] = {}  # symbol → has been notified

    @classmethod
    def from_env(cls) -> "MultiAssetNotifier":
        """Create from environment variables.

        Reads TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID from the environment.
        """
        return cls(
            bot_token=os.environ.get("TELEGRAM_BOT_TOKEN", ""),
            chat_id=os.environ.get("TELEGRAM_CHAT_ID", ""),
        )

    @property
    def enabled(self) -> bool:
        """Whether Telegram notifications are enabled (credentials present)."""
        return self._enabled

    async def handle_result(
        self,
        symbol: str,
        result: ConfluenceResult,
        is_buy_active: bool,
        session: aiohttp.ClientSession,
    ) -> bool:
        """Handle notification for a single asset result.

        Sends notification on threshold crossing (dedup per asset).
        Resets dedup when score drops below exit threshold.

        Parameters
        ----------
        symbol : str
            Asset ticker (e.g., "BTC", "SOL").
        result : ConfluenceResult
            The confluence result for this asset.
        is_buy_active : bool
            Whether the asset's score is above the entry threshold.
        session : aiohttp.ClientSession
            HTTP session for sending the Telegram message.

        Returns
        -------
        bool
            True if a notification was sent, False otherwise.
        """
        if not self._enabled:
            return False

        if is_buy_active:
            # Only send if not already notified for this symbol
            if not self._notified.get(symbol, False):
                message = self._format_message(symbol, result)
                sent = await self._send(message, session)
                if sent:
                    self._notified[symbol] = True
                return sent
        else:
            # Score dropped below exit threshold — reset dedup
            self.reset(symbol)

        return False

    def reset(self, symbol: str) -> None:
        """Reset deduplication flag for an asset (score dropped below exit)."""
        self._notified[symbol] = False

    def _format_message(self, symbol: str, result: ConfluenceResult) -> str:
        """Format notification message with asset symbol.

        Includes: asset symbol, Confluence_Score (3 decimal places),
        contributing signal names with strengths, and action "BUY".
        """
        lines = [
            "\U0001f7e2 BOTTOM DETECTOR \u2014 BUY Signal",
            "",
            f"Asset: {symbol.upper()}",
            f"Confluence Score: {result.score:.3f}",
            "",
            "Contributing Signals:",
        ]

        # List signals with their strengths (only available ones with strength > 0)
        for signal_name, strength in sorted(result.signal_strengths.items()):
            is_available = result.signal_available.get(signal_name, False)
            if is_available and strength > 0.0:
                lines.append(f"  \u2022 {signal_name}: {strength:.3f}")

        lines.append("")
        lines.append("Action: BUY")

        return "\n".join(lines)

    async def _send(self, text: str, session: aiohttp.ClientSession) -> bool:
        """Send a message via Telegram Bot API.

        On failure: logs a warning and returns False. No retry.

        Parameters
        ----------
        text : str
            Message text to send.
        session : aiohttp.ClientSession
            HTTP session for the request.

        Returns
        -------
        bool
            True if sent successfully, False on any failure.
        """
        url = f"https://api.telegram.org/bot{self._token}/sendMessage"
        try:
            async with session.post(
                url,
                json={"chat_id": self._chat_id, "text": text[:4000]},
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                if resp.status >= 400:
                    body = await resp.text()
                    logger.warning(
                        "Multi-asset Telegram notification failed HTTP %s: %s",
                        resp.status,
                        body[:200],
                    )
                    return False
                return True
        except Exception as e:
            logger.warning(
                "Multi-asset Telegram notification send failed: %s", e
            )
            return False
