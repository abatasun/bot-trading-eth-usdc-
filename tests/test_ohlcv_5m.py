"""Unit tests for the 5-minute OHLCV fetcher extension.

Tests cover:
- _validate_candle() logic
- fetch_binance_5m() pagination and validation
- OHLCVClient.get_5m() fallback chain
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.data.ohlcv import (
    OHLCVClient,
    _validate_candle,
    fetch_binance_5m,
)
from src.models import Candle


# --- _validate_candle tests ---


class TestValidateCandle:
    def test_valid_candle(self):
        c = Candle(ts=1000, open=100.0, high=110.0, low=90.0, close=105.0, volume=1000.0)
        assert _validate_candle(c) is True

    def test_zero_open(self):
        c = Candle(ts=1000, open=0.0, high=110.0, low=90.0, close=105.0, volume=1000.0)
        assert _validate_candle(c) is False

    def test_negative_close(self):
        c = Candle(ts=1000, open=100.0, high=110.0, low=90.0, close=-5.0, volume=1000.0)
        assert _validate_candle(c) is False

    def test_high_less_than_low(self):
        c = Candle(ts=1000, open=100.0, high=80.0, low=90.0, close=85.0, volume=1000.0)
        assert _validate_candle(c) is False

    def test_high_equals_low(self):
        """high == low is valid (doji candle)."""
        c = Candle(ts=1000, open=100.0, high=100.0, low=100.0, close=100.0, volume=500.0)
        assert _validate_candle(c) is True

    def test_zero_volume_is_valid(self):
        """Volume can be zero — only OHLC is validated."""
        c = Candle(ts=1000, open=100.0, high=110.0, low=90.0, close=105.0, volume=0.0)
        assert _validate_candle(c) is True

    def test_zero_high(self):
        c = Candle(ts=1000, open=100.0, high=0.0, low=0.0, close=100.0, volume=100.0)
        assert _validate_candle(c) is False

    def test_zero_low(self):
        c = Candle(ts=1000, open=100.0, high=110.0, low=0.0, close=105.0, volume=100.0)
        assert _validate_candle(c) is False


# --- fetch_binance_5m tests ---


def _make_binance_kline(ts_ms: int, price: float = 2500.0) -> list:
    """Create a mock Binance kline row."""
    return [
        ts_ms,           # open_time
        str(price),      # open
        str(price + 10), # high
        str(price - 10), # low
        str(price + 5),  # close
        "1.5",           # volume (base)
        ts_ms + 300000,  # close_time
        "3750.0",        # quote asset volume
        100,             # number of trades
        "0.75",          # taker buy base
        "1875.0",        # taker buy quote
        "0",             # ignore
    ]


class TestFetchBinance5m:
    @pytest.fixture(autouse=True)
    def clear_cache(self):
        """Clear the module-level cache before each test."""
        from src.data import ohlcv
        ohlcv._cache.clear()
        yield
        ohlcv._cache.clear()

    @pytest.mark.asyncio
    async def test_fetches_paginated_candles(self):
        """Should combine 2 paginated requests to get 1468+ candles."""
        # Create 1000 klines for batch 1 (newer) and 600 for batch 2 (older)
        base_ts = 1700000000000  # ms
        batch_1 = [_make_binance_kline(base_ts + i * 300000) for i in range(1000)]
        batch_2 = [_make_binance_kline(base_ts - (600 - i) * 300000) for i in range(600)]

        call_count = 0

        async def mock_get_with_retry(session, url, params, headers, timeout, max_retries, base_delay):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return batch_1
            return batch_2

        session = MagicMock()

        with patch("src.data.ohlcv._get_with_retry", side_effect=mock_get_with_retry):
            candles = await fetch_binance_5m(session, limit=1468)

        assert len(candles) == 1468
        assert call_count == 2
        # Candles should be sorted by timestamp
        for i in range(1, len(candles)):
            assert candles[i].ts >= candles[i - 1].ts

    @pytest.mark.asyncio
    async def test_discards_invalid_candles(self):
        """Should discard candles with invalid OHLC values."""
        base_ts = 1700000000000
        # 1600 valid candles
        valid_klines = [_make_binance_kline(base_ts + i * 300000) for i in range(1600)]
        # Add some invalid ones (zero open)
        invalid_klines = [
            [base_ts + 1600 * 300000 + i * 300000, "0", "10", "5", "8", "1.0",
             base_ts + 1601 * 300000, "0", 0, "0", "0", "0"]
            for i in range(10)
        ]

        call_count = 0

        async def mock_get_with_retry(session, url, params, headers, timeout, max_retries, base_delay):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return valid_klines[:1000] + invalid_klines
            return valid_klines[1000:]

        session = MagicMock()

        with patch("src.data.ohlcv._get_with_retry", side_effect=mock_get_with_retry):
            candles = await fetch_binance_5m(session, limit=1468)

        # Should have exactly 1468 (trimmed from 1600 valid)
        assert len(candles) == 1468
        # All returned candles should be valid
        for c in candles:
            assert _validate_candle(c)

    @pytest.mark.asyncio
    async def test_raises_if_insufficient_valid_candles(self):
        """Should raise if fewer than limit valid candles after validation."""
        base_ts = 1700000000000
        # Only 500 valid candles total
        batch_1 = [_make_binance_kline(base_ts + i * 300000) for i in range(300)]
        batch_2 = [_make_binance_kline(base_ts - (200 - i) * 300000) for i in range(200)]

        call_count = 0

        async def mock_get_with_retry(session, url, params, headers, timeout, max_retries, base_delay):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return batch_1
            return batch_2

        session = MagicMock()

        with patch("src.data.ohlcv._get_with_retry", side_effect=mock_get_with_retry):
            with pytest.raises(Exception, match="only 500 valid candles"):
                await fetch_binance_5m(session, limit=1468)

    @pytest.mark.asyncio
    async def test_uses_cache(self):
        """Should return cached data on second call within TTL."""
        base_ts = 1700000000000
        batch_1 = [_make_binance_kline(base_ts + i * 300000) for i in range(1000)]
        batch_2 = [_make_binance_kline(base_ts - (600 - i) * 300000) for i in range(600)]

        call_count = 0

        async def mock_get_with_retry(session, url, params, headers, timeout, max_retries, base_delay):
            nonlocal call_count
            call_count += 1
            if call_count <= 2:
                if call_count == 1:
                    return batch_1
                return batch_2
            raise Exception("Should not be called again")

        session = MagicMock()

        with patch("src.data.ohlcv._get_with_retry", side_effect=mock_get_with_retry):
            candles_1 = await fetch_binance_5m(session, limit=1468)
            candles_2 = await fetch_binance_5m(session, limit=1468)

        assert len(candles_1) == 1468
        assert candles_1 == candles_2
        assert call_count == 2  # Only 2 calls (both from first invocation)


# --- OHLCVClient.get_5m tests ---


class TestOHLCVClientGet5m:
    @pytest.fixture(autouse=True)
    def clear_cache(self):
        from src.data import ohlcv
        ohlcv._cache.clear()
        yield
        ohlcv._cache.clear()

    @pytest.mark.asyncio
    async def test_returns_binance_on_success(self):
        """Should return Binance data when it succeeds."""
        mock_candles = [
            Candle(ts=1000 + i * 300, open=100.0, high=110.0, low=90.0, close=105.0, volume=500.0)
            for i in range(1468)
        ]

        session = MagicMock()
        client = OHLCVClient(session, "0xpool", "binance", "base/ethusdc")

        with patch("src.data.ohlcv.fetch_binance_5m", new_callable=AsyncMock, return_value=mock_candles):
            result = await client.get_5m(limit=1468)

        assert len(result) == 1468

    @pytest.mark.asyncio
    async def test_falls_back_to_geckoterminal(self):
        """Should fall back to GeckoTerminal when Binance fails."""
        mock_candles = [
            Candle(ts=1000 + i * 300, open=100.0, high=110.0, low=90.0, close=105.0, volume=500.0)
            for i in range(1468)
        ]

        session = MagicMock()
        client = OHLCVClient(session, "0xpool", "binance", "base/ethusdc")

        with patch("src.data.ohlcv.fetch_binance_5m", new_callable=AsyncMock, side_effect=Exception("Binance down")):
            with patch("src.data.ohlcv.fetch_geckoterminal", new_callable=AsyncMock, return_value=mock_candles):
                result = await client.get_5m(limit=1468)

        assert len(result) == 1468

    @pytest.mark.asyncio
    async def test_falls_back_to_dexscreener(self):
        """Should fall back to DexScreener when both Binance and GeckoTerminal fail."""
        mock_candles = [
            Candle(ts=1000 + i * 300, open=100.0, high=110.0, low=90.0, close=105.0, volume=500.0)
            for i in range(1468)
        ]

        session = MagicMock()
        client = OHLCVClient(session, "0xpool", "binance", "base/ethusdc")

        with patch("src.data.ohlcv.fetch_binance_5m", new_callable=AsyncMock, side_effect=Exception("Binance down")):
            with patch("src.data.ohlcv.fetch_geckoterminal", new_callable=AsyncMock, side_effect=Exception("Gecko down")):
                with patch("src.data.ohlcv.fetch_dexscreener", new_callable=AsyncMock, return_value=mock_candles):
                    result = await client.get_5m(limit=1468)

        assert len(result) == 1468

    @pytest.mark.asyncio
    async def test_raises_when_all_sources_fail(self):
        """Should raise when all sources fail."""
        session = MagicMock()
        client = OHLCVClient(session, "0xpool", "binance", "base/ethusdc")

        with patch("src.data.ohlcv.fetch_binance_5m", new_callable=AsyncMock, side_effect=Exception("Binance down")):
            with patch("src.data.ohlcv.fetch_geckoterminal", new_callable=AsyncMock, side_effect=Exception("Gecko down")):
                with patch("src.data.ohlcv.fetch_dexscreener", new_callable=AsyncMock, side_effect=Exception("Dex down")):
                    with pytest.raises(Exception, match="All OHLCV sources failed"):
                        await client.get_5m(limit=1468)

    @pytest.mark.asyncio
    async def test_validates_geckoterminal_candles(self):
        """Should validate and reject insufficient GeckoTerminal candles."""
        # Only 100 valid candles from GeckoTerminal
        mock_candles = [
            Candle(ts=1000 + i * 300, open=100.0, high=110.0, low=90.0, close=105.0, volume=500.0)
            for i in range(100)
        ]

        session = MagicMock()
        client = OHLCVClient(session, "0xpool", "binance", "base/ethusdc")

        with patch("src.data.ohlcv.fetch_binance_5m", new_callable=AsyncMock, side_effect=Exception("Binance down")):
            with patch("src.data.ohlcv.fetch_geckoterminal", new_callable=AsyncMock, return_value=mock_candles):
                with patch("src.data.ohlcv.fetch_dexscreener", new_callable=AsyncMock, side_effect=Exception("Dex down")):
                    with pytest.raises(Exception, match="All OHLCV sources failed"):
                        await client.get_5m(limit=1468)
