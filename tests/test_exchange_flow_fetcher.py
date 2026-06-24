"""Unit tests for the exchange flow data fetcher."""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.bottom_detector.fetchers.exchange_flow import (
    ExchangeFlowFetcher,
    _CACHE_TTL_SECONDS,
    _CacheEntry,
)
from src.bottom_detector.models import FlowEntry


class TestExchangeFlowFetcherInit:
    """Tests for fetcher initialization."""

    def test_stores_api_url(self):
        fetcher = ExchangeFlowFetcher("https://api.example.com/flows")
        assert fetcher.api_url == "https://api.example.com/flows"

    def test_empty_url(self):
        fetcher = ExchangeFlowFetcher("")
        assert fetcher.api_url == ""


class TestExchangeFlowFetcherNoUrl:
    """Tests for behavior when no API URL is configured."""

    @pytest.mark.asyncio
    async def test_returns_none_when_no_url(self):
        fetcher = ExchangeFlowFetcher("")
        result = await fetcher.fetch()
        assert result is None


class TestExchangeFlowFetcherCaching:
    """Tests for cache behavior."""

    @pytest.mark.asyncio
    async def test_returns_cached_data_within_ttl(self):
        fetcher = ExchangeFlowFetcher("https://api.example.com/flows")
        # Pre-populate cache
        cached_data = [FlowEntry(timestamp=1700000000, net_flow=-5000.0)]
        fetcher._cache = _CacheEntry(data=cached_data, fetched_at=time.time())

        result = await fetcher.fetch()
        assert result == cached_data

    @pytest.mark.asyncio
    async def test_cache_expired_triggers_fresh_fetch(self):
        fetcher = ExchangeFlowFetcher("https://api.example.com/flows")
        # Pre-populate cache with expired data
        cached_data = [FlowEntry(timestamp=1700000000, net_flow=-5000.0)]
        fetcher._cache = _CacheEntry(
            data=cached_data,
            fetched_at=time.time() - _CACHE_TTL_SECONDS - 1,
        )

        # Mock the HTTP call to fail
        with patch.object(fetcher, "_do_fetch", new_callable=AsyncMock, return_value=None):
            result = await fetcher.fetch()

        # Stale cache should NOT be returned
        assert result is None

    @pytest.mark.asyncio
    async def test_successful_fetch_updates_cache(self):
        fetcher = ExchangeFlowFetcher("https://api.example.com/flows")
        new_data = [FlowEntry(timestamp=1700000000, net_flow=-12000.0)]

        with patch.object(fetcher, "_do_fetch", new_callable=AsyncMock, return_value=new_data):
            result = await fetcher.fetch()

        assert result == new_data
        assert fetcher._cache.data == new_data
        assert fetcher._cache.is_valid

    @pytest.mark.asyncio
    async def test_failed_fetch_invalidates_cache(self):
        fetcher = ExchangeFlowFetcher("https://api.example.com/flows")
        # Pre-populate cache with expired data
        fetcher._cache = _CacheEntry(
            data=[FlowEntry(timestamp=1700000000, net_flow=-5000.0)],
            fetched_at=time.time() - _CACHE_TTL_SECONDS - 1,
        )

        with patch.object(fetcher, "_do_fetch", new_callable=AsyncMock, return_value=None):
            result = await fetcher.fetch()

        assert result is None
        assert not fetcher._cache.is_valid


class TestExchangeFlowFetcherParsing:
    """Tests for response parsing logic."""

    def test_parse_list_response(self):
        fetcher = ExchangeFlowFetcher("https://api.example.com/flows")
        data = [
            {"timestamp": 1700000000, "net_flow": -5000.0},
            {"timestamp": 1700003600, "net_flow": -3000.0},
        ]
        result = fetcher._parse_response(data)
        assert result is not None
        assert len(result) == 2
        assert result[0].timestamp == 1700000000
        assert result[0].net_flow == -5000.0

    def test_parse_envelope_response(self):
        fetcher = ExchangeFlowFetcher("https://api.example.com/flows")
        data = {
            "data": [
                {"timestamp": 1700000000, "net_flow": -5000.0},
            ]
        }
        result = fetcher._parse_response(data)
        assert result is not None
        assert len(result) == 1

    def test_parse_result_envelope(self):
        fetcher = ExchangeFlowFetcher("https://api.example.com/flows")
        data = {
            "result": [
                {"timestamp": 1700000000, "netflow": -5000.0},
            ]
        }
        result = fetcher._parse_response(data)
        assert result is not None
        assert len(result) == 1
        assert result[0].net_flow == -5000.0

    def test_parse_alternative_field_names(self):
        fetcher = ExchangeFlowFetcher("https://api.example.com/flows")
        data = [
            {"time": 1700000000, "value": -5000.0},
            {"t": 1700003600, "flow": -3000.0},
            {"timestamp": 1700007200, "net_flow_eth": -2000.0},
        ]
        result = fetcher._parse_response(data)
        assert result is not None
        assert len(result) == 3

    def test_parse_empty_list_returns_none(self):
        fetcher = ExchangeFlowFetcher("https://api.example.com/flows")
        result = fetcher._parse_response([])
        assert result is None

    def test_parse_non_list_returns_none(self):
        fetcher = ExchangeFlowFetcher("https://api.example.com/flows")
        result = fetcher._parse_response("not a list")
        assert result is None

    def test_parse_dict_without_data_key_returns_none(self):
        fetcher = ExchangeFlowFetcher("https://api.example.com/flows")
        result = fetcher._parse_response({"status": "ok"})
        assert result is None

    def test_parse_invalid_entries_skipped(self):
        fetcher = ExchangeFlowFetcher("https://api.example.com/flows")
        data = [
            {"timestamp": 1700000000, "net_flow": -5000.0},  # valid
            {"timestamp": "invalid", "net_flow": -3000.0},  # invalid ts
            {"timestamp": 1700003600},  # missing net_flow
            "not a dict",  # not a dict
            {"timestamp": 1700007200, "net_flow": float("nan")},  # NaN
            {"timestamp": 1700010800, "net_flow": -2000.0},  # valid
        ]
        result = fetcher._parse_response(data)
        assert result is not None
        assert len(result) == 2
        assert result[0].timestamp == 1700000000
        assert result[1].timestamp == 1700010800


class TestExchangeFlowFetcherHTTP:
    """Tests for HTTP request handling (mocked)."""

    @pytest.mark.asyncio
    async def test_http_401_returns_none(self):
        fetcher = ExchangeFlowFetcher("https://api.example.com/flows")

        mock_resp = AsyncMock()
        mock_resp.status = 401
        mock_resp.__aenter__ = AsyncMock(return_value=mock_resp)
        mock_resp.__aexit__ = AsyncMock(return_value=False)

        mock_session = AsyncMock()
        mock_session.get = MagicMock(return_value=mock_resp)
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=False)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            result = await fetcher._do_fetch()

        assert result is None

    @pytest.mark.asyncio
    async def test_http_500_returns_none(self):
        fetcher = ExchangeFlowFetcher("https://api.example.com/flows")

        mock_resp = AsyncMock()
        mock_resp.status = 500
        mock_resp.__aenter__ = AsyncMock(return_value=mock_resp)
        mock_resp.__aexit__ = AsyncMock(return_value=False)

        mock_session = AsyncMock()
        mock_session.get = MagicMock(return_value=mock_resp)
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=False)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            result = await fetcher._do_fetch()

        assert result is None

    @pytest.mark.asyncio
    async def test_timeout_returns_none(self):
        fetcher = ExchangeFlowFetcher("https://api.example.com/flows")

        with patch("aiohttp.ClientSession") as mock_cls:
            mock_session = AsyncMock()
            mock_session.get = MagicMock(side_effect=TimeoutError("timed out"))
            mock_session.__aenter__ = AsyncMock(return_value=mock_session)
            mock_session.__aexit__ = AsyncMock(return_value=False)
            mock_cls.return_value = mock_session

            result = await fetcher._do_fetch()

        assert result is None

    @pytest.mark.asyncio
    async def test_successful_fetch_returns_entries(self):
        fetcher = ExchangeFlowFetcher("https://api.example.com/flows")

        response_data = [
            {"timestamp": 1700000000, "net_flow": -15000.0},
            {"timestamp": 1700003600, "net_flow": -12000.0},
        ]

        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.json = AsyncMock(return_value=response_data)
        mock_resp.__aenter__ = AsyncMock(return_value=mock_resp)
        mock_resp.__aexit__ = AsyncMock(return_value=False)

        mock_session = AsyncMock()
        mock_session.get = MagicMock(return_value=mock_resp)
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=False)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            result = await fetcher._do_fetch()

        assert result is not None
        assert len(result) == 2
        assert result[0].net_flow == -15000.0


class TestCacheEntry:
    """Tests for the _CacheEntry dataclass."""

    def test_empty_cache_is_invalid(self):
        cache = _CacheEntry()
        assert not cache.is_valid

    def test_fresh_cache_is_valid(self):
        cache = _CacheEntry(
            data=[FlowEntry(timestamp=1700000000, net_flow=-5000.0)],
            fetched_at=time.time(),
        )
        assert cache.is_valid

    def test_expired_cache_is_invalid(self):
        cache = _CacheEntry(
            data=[FlowEntry(timestamp=1700000000, net_flow=-5000.0)],
            fetched_at=time.time() - _CACHE_TTL_SECONDS - 1,
        )
        assert not cache.is_valid
