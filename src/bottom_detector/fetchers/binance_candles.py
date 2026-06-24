"""Binance candle (klines) fetcher — OHLCV data for any {SYMBOL}USDT pair.

Fetches historical candlestick data from the Binance public spot API.
Returns a list of candle dicts for the pure-function volume/RSI analyzers.

Supports configurable intervals (default "4h"; also "1d", "1w", etc.).

Timeout: 15 seconds.
On failure: logs warning, returns None.
"""

from __future__ import annotations

import asyncio
import logging

import aiohttp

logger = logging.getLogger(__name__)

BINANCE_SPOT_BASE = "https://api.binance.com"
KLINES_ENDPOINT = "/api/v3/klines"
DEFAULT_LIMIT = 200
FETCH_TIMEOUT_SECONDS = 15


class BinanceCandleFetcher:
    """Fetches OHLCV klines from Binance public API for any {SYMBOL}USDT pair.

    Parameters
    ----------
    symbol : str
        Base asset ticker (e.g., "ETH", "BTC"). Appends "USDT" automatically.
    limit : int
        Number of candles to request (default 200).
    interval : str
        Candle interval (default "4h"). Supports: "1d", "1w", "4h", etc.
    """

    def __init__(
        self, symbol: str, limit: int = DEFAULT_LIMIT, interval: str = "4h"
    ) -> None:
        self._pair = f"{symbol.upper()}USDT"
        self._limit = limit
        self._interval = interval

    @property
    def pair(self) -> str:
        """The constructed trading pair (e.g., 'ETHUSDT')."""
        return self._pair

    async def fetch(self, session: aiohttp.ClientSession) -> list[dict] | None:
        """Fetch candles from Binance with retry + exponential backoff.

        Patch 2026-06-16: tambah retry 3x dengan backoff 1s/2s/4s + jitter untuk
        handle rate limit transient. Catch juga json.JSONDecodeError.

        Parameters
        ----------
        session : aiohttp.ClientSession
            Shared HTTP session for the request.

        Returns
        -------
        list[dict] | None
            List of candle dicts with keys: timestamp, open, high, low, close, volume.
            Returns None if all retries fail.
        """
        url = (
            f"{BINANCE_SPOT_BASE}{KLINES_ENDPOINT}"
            f"?symbol={self._pair}&interval={self._interval}&limit={self._limit}"
        )

        # Patch 2026-06-16: retry with exponential backoff + jitter
        import json as _json
        import random

        max_retries = 3
        for attempt in range(max_retries):
            try:
                timeout = aiohttp.ClientTimeout(total=FETCH_TIMEOUT_SECONDS)
                async with session.get(url, timeout=timeout) as resp:
                    if resp.status == 429:  # rate limit
                        wait = (2 ** attempt) + random.uniform(0, 1)
                        logger.warning(
                            "Binance rate limit (429) for %s, retry %d/%d in %.1fs",
                            self._pair, attempt + 1, max_retries, wait,
                        )
                        await asyncio.sleep(wait)
                        continue
                    if resp.status != 200:
                        body = await resp.text()
                        logger.warning(
                            "Binance klines API status %d for %s: %s",
                            resp.status, self._pair, body[:200],
                        )
                        return None
                    try:
                        data = await resp.json()
                    except _json.JSONDecodeError as e:
                        logger.warning("Binance klines bad JSON for %s: %s", self._pair, e)
                        return None
                    return self._parse_klines(data)
            except (aiohttp.ClientError, TimeoutError) as e:
                wait = (2 ** attempt) + random.uniform(0, 1)
                logger.warning(
                    "Binance fetch failed %s (attempt %d/%d): %s, retry in %.1fs",
                    self._pair, attempt + 1, max_retries, e, wait,
                )
                if attempt < max_retries - 1:
                    await asyncio.sleep(wait)
                else:
                    return None
            except Exception as e:
                logger.warning(
                    "Binance fetch unexpected error %s: %s (%s)",
                    self._pair, e, type(e).__name__,
                )
                return None
        return None

    def _parse_klines(self, data: object) -> list[dict] | None:
        """Parse Binance klines response into candle dicts.

        Binance klines format (list of lists):
        [
            [open_time, open, high, low, close, volume, close_time, ...],
            ...
        ]

        Returns list of dicts with keys: timestamp, open, high, low, close, volume.
        Returns None on parse failure.
        """
        if not isinstance(data, list):
            logger.warning("Binance klines response is not a list for %s", self._pair)
            return None

        candles: list[dict] = []
        for item in data:
            try:
                candle = {
                    "timestamp": int(item[0]) // 1000,  # ms → seconds
                    "open": float(item[1]),
                    "high": float(item[2]),
                    "low": float(item[3]),
                    "close": float(item[4]),
                    "volume": float(item[5]),
                }
                candles.append(candle)
            except (IndexError, ValueError, TypeError) as e:
                logger.warning(
                    "Binance klines parse error for %s: %s", self._pair, e
                )
                return None

        if not candles:
            logger.warning("Binance klines: empty response for %s", self._pair)
            return None

        return candles
