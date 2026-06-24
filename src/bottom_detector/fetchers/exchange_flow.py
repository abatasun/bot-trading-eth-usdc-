"""Exchange net-flow data fetcher.

Fetches exchange net flow data from a configurable API endpoint
(BOTTOM_FLOW_API environment variable). Implements:
- 15-second timeout
- Response validation (numeric net flow value)
- 24-hour cache with strict staleness policy
- Graceful degradation on error/timeout/missing auth

The fetcher returns a list of FlowEntry objects suitable for passing
to the pure-function exchange flow analyzer.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

import aiohttp

from src.bottom_detector.models import FlowEntry

logger = logging.getLogger(__name__)

# Cache validity period in seconds (24 hours)
_CACHE_TTL_SECONDS: int = 24 * 60 * 60

# Request timeout in seconds
_REQUEST_TIMEOUT_SECONDS: int = 15


@dataclass
class _CacheEntry:
    """Internal cache entry for exchange flow data."""

    data: list[FlowEntry] = field(default_factory=list)
    fetched_at: float = 0.0  # time.time() when data was fetched

    @property
    def is_valid(self) -> bool:
        """Return True if cache is still within TTL."""
        if not self.data:
            return False
        return (time.time() - self.fetched_at) < _CACHE_TTL_SECONDS


class ExchangeFlowFetcher:
    """Fetches exchange net flow data from a configurable API endpoint.

    Parameters
    ----------
    api_url : str
        The API endpoint URL (from BOTTOM_FLOW_API env var or
        BottomDetectorSettings.flow_api).
    """

    def __init__(self, api_url: str) -> None:
        self._api_url: str = api_url
        self._cache: _CacheEntry = _CacheEntry()

    @property
    def api_url(self) -> str:
        """Return the configured API URL."""
        return self._api_url

    async def fetch(self) -> list[FlowEntry] | None:
        """Fetch exchange net flow data.

        Returns a list of FlowEntry on success, or None if the signal
        should be marked unavailable (error, timeout, missing auth,
        missing API URL).

        On fresh fetch failure, cached data is NOT returned (staleness
        policy: never use stale cached data on fresh fetch failure).
        """
        # If no API URL configured, signal is unavailable
        if not self._api_url:
            logger.warning("Exchange flow API URL not configured (BOTTOM_FLOW_API)")
            return None

        # If cache is still valid, return cached data
        if self._cache.is_valid:
            logger.debug("Returning cached exchange flow data (age=%.0fs)", time.time() - self._cache.fetched_at)
            return self._cache.data

        # Attempt fresh fetch
        result = await self._do_fetch()

        if result is not None:
            # Update cache on success
            self._cache = _CacheEntry(data=result, fetched_at=time.time())
            return result

        # Fresh fetch failed — invalidate cache (never use stale data)
        self._cache = _CacheEntry()
        return None

    async def _do_fetch(self) -> list[FlowEntry] | None:
        """Perform the actual HTTP request and parse the response.

        Returns parsed FlowEntry list on success, None on any failure.
        """
        timeout = aiohttp.ClientTimeout(total=_REQUEST_TIMEOUT_SECONDS)

        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(self._api_url) as resp:
                    if resp.status == 401 or resp.status == 403:
                        logger.warning(
                            "Exchange flow API auth error (HTTP %d)", resp.status
                        )
                        return None

                    if resp.status >= 400:
                        logger.warning(
                            "Exchange flow API error (HTTP %d)", resp.status
                        )
                        return None

                    data = await resp.json()
                    return self._parse_response(data)

        except aiohttp.ClientError as exc:
            logger.warning("Exchange flow API request failed: %s", str(exc)[:200])
            return None
        except TimeoutError:
            logger.warning("Exchange flow API request timed out (>%ds)", _REQUEST_TIMEOUT_SECONDS)
            return None
        except Exception as exc:
            logger.warning("Exchange flow API unexpected error: %s", str(exc)[:200])
            return None

    def _parse_response(self, data: object) -> list[FlowEntry] | None:
        """Parse and validate the API response.

        Expects either:
        - A list of objects with 'timestamp' and 'net_flow' (or 'netflow'/'value') fields
        - A dict with a 'data' key containing such a list

        Returns None if validation fails.
        """
        # Unwrap if response has a 'data' envelope
        if isinstance(data, dict):
            data = data.get("data", data.get("result", data.get("flows", None)))
            if data is None:
                logger.warning("Exchange flow API response missing data field")
                return None

        if not isinstance(data, list):
            logger.warning("Exchange flow API response is not a list")
            return None

        if not data:
            logger.warning("Exchange flow API returned empty data")
            return None

        entries: list[FlowEntry] = []
        for item in data:
            entry = self._parse_entry(item)
            if entry is not None:
                entries.append(entry)

        if not entries:
            logger.warning("Exchange flow API: no valid entries after parsing")
            return None

        return entries

    def _parse_entry(self, item: object) -> FlowEntry | None:
        """Parse a single flow entry from the API response.

        Accepts various field naming conventions:
        - timestamp: 'timestamp', 'time', 't'
        - net_flow: 'net_flow', 'netflow', 'value', 'flow', 'net_flow_eth'
        """
        if not isinstance(item, dict):
            return None

        # Parse timestamp
        ts = item.get("timestamp") or item.get("time") or item.get("t")
        if ts is None:
            return None

        try:
            ts_val = int(float(ts))
        except (ValueError, TypeError):
            return None

        # Parse net flow value
        net_flow_raw = (
            item.get("net_flow")
            or item.get("netflow")
            or item.get("value")
            or item.get("flow")
            or item.get("net_flow_eth")
        )
        if net_flow_raw is None:
            return None

        try:
            net_flow_val = float(net_flow_raw)
        except (ValueError, TypeError):
            return None

        # Validate: must be a finite numeric value
        if not _is_finite(net_flow_val):
            return None

        return FlowEntry(timestamp=ts_val, net_flow=net_flow_val)


def _is_finite(value: float) -> bool:
    """Check if a float value is finite (not NaN or Inf)."""
    import math

    return math.isfinite(value)
