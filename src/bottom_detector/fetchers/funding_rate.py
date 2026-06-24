"""Funding rate fetcher — Binance (primary) with Bybit fallback.

Fetches ETH perpetual futures funding rates from external APIs and returns
a list of FundingRateEntry objects for the pure-function analyzer.

Caching:
- Successful fetches are cached for 8 hours.
- On fresh fetch failure, stale cache is NEVER used — signal is marked unavailable.

Timeout: 15 seconds per source.
Validation: rate must be between -0.1 and 0.1 inclusive.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

import aiohttp

from src.bottom_detector.models import FundingRateEntry

logger = logging.getLogger(__name__)

# API endpoints
BINANCE_FAPI_BASE = "https://fapi.binance.com"
BYBIT_API_BASE = "https://api.bybit.com"

# Binance uses ETHUSDT for perpetual futures
BINANCE_SYMBOL = "ETHUSDT"
# Bybit uses ETHUSDT for linear perpetual
BYBIT_SYMBOL = "ETHUSDT"

# Constants
FETCH_TIMEOUT_SECONDS = 15
CACHE_TTL_SECONDS = 8 * 3600  # 8 hours
RATE_MIN = -0.1
RATE_MAX = 0.1
FUNDING_RATE_LIMIT = 20  # Number of recent entries to fetch


@dataclass
class _CacheEntry:
    """Internal cache for fetched funding rate data."""

    entries: list[FundingRateEntry] = field(default_factory=list)
    fetched_at: float = 0.0  # time.time() when data was fetched


class FundingRateFetcher:
    """Fetches perpetual funding rates with Binance primary / Bybit fallback.

    Parameters
    ----------
    symbol : str
        Trading pair symbol (e.g., "ETHUSDT", "BTCUSDT").
        Defaults to "ETHUSDT" for backward compatibility.
    cache_ttl_seconds : float
        Cache TTL in seconds (default 8 hours).
    limit : int
        Number of recent funding rate entries to fetch (default 20).
        The macro detector uses 100 to cover 30+ days of 8-hourly data.

    Usage:
        fetcher = FundingRateFetcher()
        entries = await fetcher.fetch()
        # entries is list[FundingRateEntry] or None if all sources failed
    """

    def __init__(
        self,
        symbol: str = "ETHUSDT",
        cache_ttl_seconds: float = CACHE_TTL_SECONDS,
        limit: int = FUNDING_RATE_LIMIT,
    ) -> None:
        self._symbol = symbol.upper()
        self._limit = limit
        self._cache: _CacheEntry | None = None
        self._cache_ttl = cache_ttl_seconds

    async def fetch(
        self, session: aiohttp.ClientSession | None = None
    ) -> list[FundingRateEntry] | None:
        """Fetch funding rates, using cache if valid.

        Returns a list of FundingRateEntry on success, or None if all sources
        are exhausted and no valid cached data exists.

        If a session is provided it will be reused; otherwise a temporary
        session is created for this call.
        """
        # Check cache validity
        if self._cache is not None:
            age = time.time() - self._cache.fetched_at
            if age < self._cache_ttl:
                logger.debug("Funding rate cache hit (age=%.0fs)", age)
                return self._cache.entries

        # Cache expired or empty — attempt fresh fetch
        if session is not None:
            result = await self._fetch_fresh(session)
        else:
            timeout = aiohttp.ClientTimeout(total=FETCH_TIMEOUT_SECONDS)
            async with aiohttp.ClientSession(timeout=timeout) as new_session:
                result = await self._fetch_fresh(new_session)

        if result is not None:
            # Update cache with fresh data
            self._cache = _CacheEntry(entries=result, fetched_at=time.time())
            return result

        # All sources exhausted — never use stale cache
        logger.warning("All funding rate sources exhausted; signal unavailable")
        self._cache = None
        return None

    async def _fetch_fresh(
        self, session: aiohttp.ClientSession
    ) -> list[FundingRateEntry] | None:
        """Try Binance first, then Bybit fallback."""
        # Primary: Binance
        result = await self._fetch_binance(session)
        if result is not None:
            return result

        # Fallback: Bybit
        result = await self._fetch_bybit(session)
        if result is not None:
            return result

        return None

    async def _fetch_binance(
        self, session: aiohttp.ClientSession
    ) -> list[FundingRateEntry] | None:
        """Fetch from Binance Futures API.

        Endpoint: GET /fapi/v1/fundingRate?symbol=ETHUSDT&limit=20
        Response: [{"symbol":"ETHUSDT","fundingRate":"0.00010000",
                    "fundingTime":1700000000000, "markPrice": "..."}, ...]
        """
        url = (
            f"{BINANCE_FAPI_BASE}/fapi/v1/fundingRate"
            f"?symbol={self._symbol}&limit={self._limit}"
        )
        try:
            timeout = aiohttp.ClientTimeout(total=FETCH_TIMEOUT_SECONDS)
            async with session.get(url, timeout=timeout) as resp:
                if resp.status != 200:
                    logger.warning(
                        "Binance funding rate API returned status %d", resp.status
                    )
                    return None
                data = await resp.json()
                return self._parse_binance_response(data)
        except (aiohttp.ClientError, TimeoutError) as e:
            logger.warning("Binance funding rate fetch failed: %s", e)
            return None

    async def _fetch_bybit(
        self, session: aiohttp.ClientSession
    ) -> list[FundingRateEntry] | None:
        """Fetch from Bybit API (fallback).

        Endpoint: GET /v5/market/funding/history?category=linear&symbol=ETHUSDT&limit=20
        Response: {"retCode":0,"result":{"list":[
            {"symbol":"ETHUSDT","fundingRate":"0.0001","fundingRateTimestamp":"1700000000000"},
            ...
        ]}}
        """
        url = (
            f"{BYBIT_API_BASE}/v5/market/funding/history"
            f"?category=linear&symbol={self._symbol}&limit={self._limit}"
        )
        try:
            timeout = aiohttp.ClientTimeout(total=FETCH_TIMEOUT_SECONDS)
            async with session.get(url, timeout=timeout) as resp:
                if resp.status != 200:
                    logger.warning(
                        "Bybit funding rate API returned status %d", resp.status
                    )
                    return None
                data = await resp.json()
                return self._parse_bybit_response(data)
        except (aiohttp.ClientError, TimeoutError) as e:
            logger.warning("Bybit funding rate fetch failed: %s", e)
            return None

    def _parse_binance_response(
        self, data: object
    ) -> list[FundingRateEntry] | None:
        """Parse Binance funding rate response into FundingRateEntry list."""
        if not isinstance(data, list):
            logger.warning("Binance response is not a list")
            return None

        entries: list[FundingRateEntry] = []
        for item in data:
            try:
                rate = float(item["fundingRate"])
                # fundingTime is in milliseconds
                timestamp = int(item["fundingTime"]) // 1000

                if not self._validate_rate(rate):
                    logger.warning(
                        "Binance: invalid rate %.6f (outside [%.1f, %.1f])",
                        rate,
                        RATE_MIN,
                        RATE_MAX,
                    )
                    return None

                entries.append(FundingRateEntry(timestamp=timestamp, rate=rate))
            except (KeyError, ValueError, TypeError) as e:
                logger.warning("Binance: failed to parse entry: %s", e)
                return None

        if not entries:
            logger.warning("Binance: empty response after parsing")
            return None

        # Sort by timestamp ascending (oldest first)
        entries.sort(key=lambda e: e.timestamp)
        return entries

    def _parse_bybit_response(
        self, data: object
    ) -> list[FundingRateEntry] | None:
        """Parse Bybit funding rate response into FundingRateEntry list."""
        if not isinstance(data, dict):
            logger.warning("Bybit response is not a dict")
            return None

        ret_code = data.get("retCode")
        if ret_code != 0:
            logger.warning("Bybit API returned retCode=%s", ret_code)
            return None

        result = data.get("result")
        if not isinstance(result, dict):
            logger.warning("Bybit: 'result' field missing or not a dict")
            return None

        items = result.get("list")
        if not isinstance(items, list):
            logger.warning("Bybit: 'result.list' field missing or not a list")
            return None

        entries: list[FundingRateEntry] = []
        for item in items:
            try:
                rate = float(item["fundingRate"])
                # fundingRateTimestamp is in milliseconds
                timestamp = int(item["fundingRateTimestamp"]) // 1000

                if not self._validate_rate(rate):
                    logger.warning(
                        "Bybit: invalid rate %.6f (outside [%.1f, %.1f])",
                        rate,
                        RATE_MIN,
                        RATE_MAX,
                    )
                    return None

                entries.append(FundingRateEntry(timestamp=timestamp, rate=rate))
            except (KeyError, ValueError, TypeError) as e:
                logger.warning("Bybit: failed to parse entry: %s", e)
                return None

        if not entries:
            logger.warning("Bybit: empty response after parsing")
            return None

        # Sort by timestamp ascending (oldest first)
        entries.sort(key=lambda e: e.timestamp)
        return entries

    @staticmethod
    def _validate_rate(rate: float) -> bool:
        """Validate that a funding rate is within acceptable bounds."""
        return RATE_MIN <= rate <= RATE_MAX
