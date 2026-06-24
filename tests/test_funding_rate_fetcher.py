"""Unit tests for the Funding Rate Fetcher.

Tests cover acceptance criteria from Requirements 8:
- Binance primary source (8.1)
- Bybit fallback on primary failure/timeout (8.3)
- 15s timeout (8.5)
- Cache for 8 hours (8.5)
- Validation: rate between -0.1 and 0.1 (8.8)
- Mark signal unavailable if all sources exhausted (8.6)
- Never use stale cached data on fresh fetch failure (8.6)
"""

from __future__ import annotations

import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.bottom_detector.fetchers.funding_rate import (
    BINANCE_FAPI_BASE,
    BYBIT_API_BASE,
    CACHE_TTL_SECONDS,
    FETCH_TIMEOUT_SECONDS,
    FundingRateFetcher,
    RATE_MAX,
    RATE_MIN,
)
from src.bottom_detector.models import FundingRateEntry


# ── Helpers ───────────────────────────────────────────────────────────────


def _binance_response(rates: list[tuple[int, float]]) -> list[dict]:
    """Create a mock Binance API response."""
    return [
        {
            "symbol": "ETHUSDT",
            "fundingRate": str(rate),
            "fundingTime": ts * 1000,  # ms
            "markPrice": "2000.00",
        }
        for ts, rate in rates
    ]


def _bybit_response(rates: list[tuple[int, float]]) -> dict:
    """Create a mock Bybit API response."""
    return {
        "retCode": 0,
        "result": {
            "list": [
                {
                    "symbol": "ETHUSDT",
                    "fundingRate": str(rate),
                    "fundingRateTimestamp": str(ts * 1000),
                }
                for ts, rate in rates
            ]
        },
    }


class _MockResponse:
    """Mock aiohttp response context manager."""

    def __init__(self, status: int, json_data: object):
        self.status = status
        self._json_data = json_data

    async def json(self):
        return self._json_data

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass


class _MockSession:
    """Mock aiohttp session that routes requests to Binance/Bybit handlers."""

    def __init__(
        self,
        binance_response: _MockResponse | None = None,
        bybit_response: _MockResponse | None = None,
        binance_error: Exception | None = None,
        bybit_error: Exception | None = None,
    ):
        self._binance_response = binance_response
        self._bybit_response = bybit_response
        self._binance_error = binance_error
        self._bybit_error = bybit_error

    def get(self, url: str, **kwargs):
        if BINANCE_FAPI_BASE in url:
            if self._binance_error:
                raise self._binance_error
            return self._binance_response
        elif BYBIT_API_BASE in url:
            if self._bybit_error:
                raise self._bybit_error
            return self._bybit_response
        raise ValueError(f"Unexpected URL: {url}")


# ── Tests ─────────────────────────────────────────────────────────────────


class TestFundingRateFetcherBinancePrimary:
    """Test Binance as primary source."""

    @pytest.mark.asyncio
    async def test_successful_binance_fetch(self):
        """Binance returns valid data → entries parsed correctly."""
        rates = [(1700000000, 0.0001), (1700028800, -0.0002)]
        session = _MockSession(
            binance_response=_MockResponse(200, _binance_response(rates))
        )
        fetcher = FundingRateFetcher()
        result = await fetcher.fetch(session)

        assert result is not None
        assert len(result) == 2
        assert result[0].timestamp == 1700000000
        assert result[0].rate == 0.0001
        assert result[1].timestamp == 1700028800
        assert result[1].rate == -0.0002

    @pytest.mark.asyncio
    async def test_binance_returns_sorted_by_timestamp(self):
        """Entries are sorted ascending by timestamp."""
        rates = [(1700028800, -0.0002), (1700000000, 0.0001)]
        session = _MockSession(
            binance_response=_MockResponse(200, _binance_response(rates))
        )
        fetcher = FundingRateFetcher()
        result = await fetcher.fetch(session)

        assert result is not None
        assert result[0].timestamp < result[1].timestamp


class TestFundingRateFetcherBybitFallback:
    """Test Bybit fallback when Binance fails."""

    @pytest.mark.asyncio
    async def test_bybit_fallback_on_binance_error(self):
        """Binance fails → Bybit used as fallback."""
        import aiohttp

        rates = [(1700000000, -0.0003)]
        session = _MockSession(
            binance_error=aiohttp.ClientError("connection failed"),
            bybit_response=_MockResponse(200, _bybit_response(rates)),
        )
        fetcher = FundingRateFetcher()
        result = await fetcher.fetch(session)

        assert result is not None
        assert len(result) == 1
        assert result[0].rate == -0.0003

    @pytest.mark.asyncio
    async def test_bybit_fallback_on_binance_http_error(self):
        """Binance returns non-200 → Bybit used as fallback."""
        rates = [(1700000000, 0.0001)]
        session = _MockSession(
            binance_response=_MockResponse(500, {}),
            bybit_response=_MockResponse(200, _bybit_response(rates)),
        )
        fetcher = FundingRateFetcher()
        result = await fetcher.fetch(session)

        assert result is not None
        assert len(result) == 1

    @pytest.mark.asyncio
    async def test_bybit_fallback_on_binance_timeout(self):
        """Binance times out → Bybit used as fallback."""
        rates = [(1700000000, 0.0001)]
        session = _MockSession(
            binance_error=TimeoutError("timed out"),
            bybit_response=_MockResponse(200, _bybit_response(rates)),
        )
        fetcher = FundingRateFetcher()
        result = await fetcher.fetch(session)

        assert result is not None
        assert len(result) == 1


class TestFundingRateFetcherAllSourcesExhausted:
    """Test behavior when all sources fail."""

    @pytest.mark.asyncio
    async def test_returns_none_when_all_fail(self):
        """Both Binance and Bybit fail → returns None."""
        import aiohttp

        session = _MockSession(
            binance_error=aiohttp.ClientError("fail"),
            bybit_error=aiohttp.ClientError("fail"),
        )
        fetcher = FundingRateFetcher()
        result = await fetcher.fetch(session)

        assert result is None

    @pytest.mark.asyncio
    async def test_returns_none_when_both_http_error(self):
        """Both return non-200 → returns None."""
        session = _MockSession(
            binance_response=_MockResponse(503, {}),
            bybit_response=_MockResponse(429, {}),
        )
        fetcher = FundingRateFetcher()
        result = await fetcher.fetch(session)

        assert result is None


class TestFundingRateFetcherValidation:
    """Test rate validation (must be between -0.1 and 0.1)."""

    @pytest.mark.asyncio
    async def test_rejects_rate_above_max(self):
        """Rate > 0.1 → entire response rejected, try fallback."""
        rates = [(1700000000, 0.15)]  # Invalid
        session = _MockSession(
            binance_response=_MockResponse(200, _binance_response(rates)),
            bybit_response=_MockResponse(500, {}),
        )
        fetcher = FundingRateFetcher()
        result = await fetcher.fetch(session)

        assert result is None

    @pytest.mark.asyncio
    async def test_rejects_rate_below_min(self):
        """Rate < -0.1 → entire response rejected, try fallback."""
        rates = [(1700000000, -0.15)]  # Invalid
        session = _MockSession(
            binance_response=_MockResponse(200, _binance_response(rates)),
            bybit_response=_MockResponse(500, {}),
        )
        fetcher = FundingRateFetcher()
        result = await fetcher.fetch(session)

        assert result is None

    @pytest.mark.asyncio
    async def test_accepts_boundary_rates(self):
        """Rates at exactly -0.1 and 0.1 are valid."""
        rates = [(1700000000, RATE_MIN), (1700028800, RATE_MAX)]
        session = _MockSession(
            binance_response=_MockResponse(200, _binance_response(rates))
        )
        fetcher = FundingRateFetcher()
        result = await fetcher.fetch(session)

        assert result is not None
        assert len(result) == 2


class TestFundingRateFetcherCaching:
    """Test 8-hour cache behavior."""

    @pytest.mark.asyncio
    async def test_cache_hit_within_ttl(self):
        """Second call within 8h returns cached data without API call."""
        rates = [(1700000000, 0.0001)]
        session = _MockSession(
            binance_response=_MockResponse(200, _binance_response(rates))
        )
        fetcher = FundingRateFetcher()

        # First fetch — hits API
        result1 = await fetcher.fetch(session)
        assert result1 is not None

        # Second fetch — should use cache (even with a failing session)
        import aiohttp

        failing_session = _MockSession(
            binance_error=aiohttp.ClientError("should not be called"),
            bybit_error=aiohttp.ClientError("should not be called"),
        )
        result2 = await fetcher.fetch(failing_session)
        assert result2 is not None
        assert result2 == result1

    @pytest.mark.asyncio
    async def test_cache_expired_triggers_fresh_fetch(self):
        """After 8h, cache is expired and fresh fetch is attempted."""
        rates_old = [(1700000000, 0.0001)]
        rates_new = [(1700028800, -0.0005)]

        session_old = _MockSession(
            binance_response=_MockResponse(200, _binance_response(rates_old))
        )
        fetcher = FundingRateFetcher(cache_ttl_seconds=1)  # 1s TTL for test

        # First fetch
        result1 = await fetcher.fetch(session_old)
        assert result1 is not None

        # Simulate cache expiry
        fetcher._cache.fetched_at = time.time() - 2  # expired

        # New fetch with new data
        session_new = _MockSession(
            binance_response=_MockResponse(200, _binance_response(rates_new))
        )
        result2 = await fetcher.fetch(session_new)
        assert result2 is not None
        assert result2[0].rate == -0.0005

    @pytest.mark.asyncio
    async def test_never_use_stale_cache_on_failure(self):
        """When cache is expired and fresh fetch fails, return None (not stale data)."""
        import aiohttp

        rates = [(1700000000, 0.0001)]
        session = _MockSession(
            binance_response=_MockResponse(200, _binance_response(rates))
        )
        fetcher = FundingRateFetcher(cache_ttl_seconds=1)

        # First fetch — populates cache
        result1 = await fetcher.fetch(session)
        assert result1 is not None

        # Expire cache
        fetcher._cache.fetched_at = time.time() - 2

        # Fresh fetch fails
        failing_session = _MockSession(
            binance_error=aiohttp.ClientError("fail"),
            bybit_error=aiohttp.ClientError("fail"),
        )
        result2 = await fetcher.fetch(failing_session)

        # Must NOT return stale data
        assert result2 is None
        # Cache should be cleared
        assert fetcher._cache is None


class TestFundingRateFetcherParsing:
    """Test response parsing edge cases."""

    @pytest.mark.asyncio
    async def test_binance_non_list_response(self):
        """Binance returns non-list → fallback to Bybit."""
        rates = [(1700000000, 0.0001)]
        session = _MockSession(
            binance_response=_MockResponse(200, {"error": "unexpected"}),
            bybit_response=_MockResponse(200, _bybit_response(rates)),
        )
        fetcher = FundingRateFetcher()
        result = await fetcher.fetch(session)

        assert result is not None
        assert result[0].rate == 0.0001

    @pytest.mark.asyncio
    async def test_bybit_non_zero_retcode(self):
        """Bybit returns non-zero retCode → treated as failure."""
        import aiohttp

        session = _MockSession(
            binance_error=aiohttp.ClientError("fail"),
            bybit_response=_MockResponse(200, {"retCode": 10001, "result": {}}),
        )
        fetcher = FundingRateFetcher()
        result = await fetcher.fetch(session)

        assert result is None

    @pytest.mark.asyncio
    async def test_binance_missing_fields(self):
        """Binance entry missing required fields → fallback."""
        bad_data = [{"symbol": "ETHUSDT"}]  # missing fundingRate, fundingTime
        rates = [(1700000000, 0.0001)]
        session = _MockSession(
            binance_response=_MockResponse(200, bad_data),
            bybit_response=_MockResponse(200, _bybit_response(rates)),
        )
        fetcher = FundingRateFetcher()
        result = await fetcher.fetch(session)

        assert result is not None
        assert result[0].rate == 0.0001

    @pytest.mark.asyncio
    async def test_binance_empty_list(self):
        """Binance returns empty list → fallback."""
        rates = [(1700000000, 0.0001)]
        session = _MockSession(
            binance_response=_MockResponse(200, []),
            bybit_response=_MockResponse(200, _bybit_response(rates)),
        )
        fetcher = FundingRateFetcher()
        result = await fetcher.fetch(session)

        assert result is not None
