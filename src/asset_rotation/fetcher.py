"""Fetcher for asset rotation bot — reuses existing BinanceCandleFetcher pattern."""

from __future__ import annotations

import asyncio
import logging

import aiohttp

from src.bottom_detector.fetchers.binance_candles import BinanceCandleFetcher

logger = logging.getLogger(__name__)

DEFAULT_LIMIT = 200
FETCH_TIMEOUT_SECONDS = 15


async def _fetch_single(
    symbol: str,
    session: aiohttp.ClientSession,
    limit: int,
    interval: str,
) -> list[dict] | None:
    """Fetch candles for a single symbol.

    Parameters
    ----------
    symbol : str
        Trading pair symbol (e.g., "ETH").
    session : aiohttp.ClientSession
        Shared HTTP session.
    limit : int
        Number of candles to request.
    interval : str
        Candle interval (e.g., "4h").

    Returns
    -------
    list[dict] | None
        List of candle dicts with keys: timestamp, open, high, low, close, volume.
        Returns None on failure.
    """
    fetcher = BinanceCandleFetcher(symbol=symbol, limit=limit, interval=interval)
    result = await fetcher.fetch(session)
    if result is None:
        logger.warning("Failed to fetch candles for %s", symbol)
    return result


async def fetch_all(
    assets: list[str],
    session: aiohttp.ClientSession,
    limit: int = 200,
    interval: str = "4h",
) -> dict[str, list[dict] | None]:
    """Fetch candles for all assets concurrently.

    Parameters
    ----------
    assets : list[str]
        List of trading pair symbols (e.g., ["ETH", "BTC"]).
    session : aiohttp.ClientSession
        Shared HTTP session.
    limit : int
        Number of candles to request per asset.
    interval : str
        Candle interval (e.g., "4h").

    Returns
    -------
    dict[str, list[dict] | None]
        Candles keyed by symbol. None values indicate fetch failure.
    """
    coros = [
        _fetch_single(symbol, session, limit, interval)
        for symbol in assets
    ]
    results = await asyncio.gather(*coros, return_exceptions=True)

    out = {}
    for i, sym in enumerate(assets):
        r = results[i]
        if isinstance(r, Exception) or r is None:
            out[sym] = None
        else:
            out[sym] = r

    return out