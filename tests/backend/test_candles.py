"""Tests for the candles router."""

from unittest.mock import AsyncMock, patch, PropertyMock

import pytest
from httpx import ASGITransport, AsyncClient

from src.dashboard.backend.main import create_app
from src.dashboard.backend.models.candle import Candle


@pytest.fixture
def app():
    return create_app()


@pytest.fixture
async def client(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


def _make_candles(n: int) -> list[Candle]:
    """Create n sample candles for testing."""
    return [
        Candle(
            timestamp=1700000000000 + i * 60000,
            open=2000.0 + i,
            high=2010.0 + i,
            low=1990.0 + i,
            close=2005.0 + i,
            volume=100.0 + i,
        )
        for i in range(n)
    ]


class TestCandlesEndpointValidation:
    """Tests for parameter validation on GET /api/candles."""

    async def test_invalid_interval_returns_422(self, client: AsyncClient):
        resp = await client.get("/api/candles", params={"interval": "2h"})
        assert resp.status_code == 422
        body = resp.json()
        assert "Invalid interval" in body["error"]
        assert "2h" in body["error"]
        # Should list valid intervals
        assert "1m" in body["error"]
        assert "1h" in body["error"]
        assert "1d" in body["error"]

    async def test_invalid_interval_random_string_returns_422(self, client: AsyncClient):
        resp = await client.get("/api/candles", params={"interval": "abc"})
        assert resp.status_code == 422
        body = resp.json()
        assert "Invalid interval" in body["error"]

    async def test_limit_zero_returns_422(self, client: AsyncClient):
        resp = await client.get("/api/candles", params={"limit": 0})
        assert resp.status_code == 422
        body = resp.json()
        assert "Invalid limit" in body["error"]
        assert "1–1000" in body["error"]

    async def test_limit_negative_returns_422(self, client: AsyncClient):
        resp = await client.get("/api/candles", params={"limit": -5})
        assert resp.status_code == 422
        body = resp.json()
        assert "Invalid limit" in body["error"]

    async def test_limit_over_1000_returns_422(self, client: AsyncClient):
        resp = await client.get("/api/candles", params={"limit": 1001})
        assert resp.status_code == 422
        body = resp.json()
        assert "Invalid limit" in body["error"]

    async def test_valid_intervals_accepted(self, client: AsyncClient):
        """All valid intervals should not return 422."""
        valid_intervals = ["1m", "5m", "15m", "1h", "4h", "1d"]
        for interval in valid_intervals:
            with patch(
                "src.dashboard.backend.routers.candles.get_price_service"
            ) as mock_get:
                mock_svc = AsyncMock()
                mock_svc.binance_connected = True
                mock_svc.cache_available = True
                mock_svc.get_cached_candles = AsyncMock(return_value=[])
                mock_get.return_value = mock_svc

                resp = await client.get(
                    "/api/candles", params={"interval": interval}
                )
                assert resp.status_code == 200, f"Interval {interval} should be valid"


class TestCandlesEndpointDefaults:
    """Tests for default parameter values."""

    async def test_default_interval_is_1h(self, client: AsyncClient):
        with patch(
            "src.dashboard.backend.routers.candles.get_price_service"
        ) as mock_get:
            mock_svc = AsyncMock()
            mock_svc.binance_connected = True
            mock_svc.cache_available = True
            mock_svc.get_cached_candles = AsyncMock(return_value=[])
            mock_get.return_value = mock_svc

            await client.get("/api/candles")
            mock_svc.get_cached_candles.assert_called_once_with("1h", 200)

    async def test_default_limit_is_200(self, client: AsyncClient):
        with patch(
            "src.dashboard.backend.routers.candles.get_price_service"
        ) as mock_get:
            mock_svc = AsyncMock()
            mock_svc.binance_connected = True
            mock_svc.cache_available = True
            mock_svc.get_cached_candles = AsyncMock(return_value=[])
            mock_get.return_value = mock_svc

            await client.get("/api/candles")
            mock_svc.get_cached_candles.assert_called_once_with("1h", 200)


class TestCandlesEndpointStaleCache:
    """Tests for X-Data-Stale header behavior."""

    async def test_stale_header_when_binance_disconnected_with_cache(
        self, client: AsyncClient
    ):
        with patch(
            "src.dashboard.backend.routers.candles.get_price_service"
        ) as mock_get:
            mock_svc = AsyncMock()
            mock_svc.binance_connected = False
            mock_svc.cache_available = True
            mock_svc.get_cached_candles = AsyncMock(return_value=_make_candles(5))
            mock_get.return_value = mock_svc

            resp = await client.get("/api/candles", params={"interval": "1h"})
            assert resp.status_code == 200
            assert resp.headers.get("x-data-stale") == "true"

    async def test_no_stale_header_when_binance_connected(self, client: AsyncClient):
        with patch(
            "src.dashboard.backend.routers.candles.get_price_service"
        ) as mock_get:
            mock_svc = AsyncMock()
            mock_svc.binance_connected = True
            mock_svc.cache_available = True
            mock_svc.get_cached_candles = AsyncMock(return_value=_make_candles(5))
            mock_get.return_value = mock_svc

            resp = await client.get("/api/candles", params={"interval": "1h"})
            assert resp.status_code == 200
            assert "x-data-stale" not in resp.headers


class TestCandlesEndpoint503:
    """Tests for 503 when no cache and Binance unavailable."""

    async def test_503_when_no_cache_and_binance_disconnected(
        self, client: AsyncClient
    ):
        with patch(
            "src.dashboard.backend.routers.candles.get_price_service"
        ) as mock_get:
            mock_svc = AsyncMock()
            mock_svc.binance_connected = False
            mock_svc.cache_available = False
            mock_svc.get_cached_candles = AsyncMock(return_value=[])
            mock_get.return_value = mock_svc

            resp = await client.get("/api/candles", params={"interval": "1h"})
            assert resp.status_code == 503
            body = resp.json()
            assert "error" in body


class TestCandlesEndpointSuccess:
    """Tests for successful candle retrieval."""

    async def test_returns_candles_as_json_array(self, client: AsyncClient):
        candles = _make_candles(3)
        with patch(
            "src.dashboard.backend.routers.candles.get_price_service"
        ) as mock_get:
            mock_svc = AsyncMock()
            mock_svc.binance_connected = True
            mock_svc.cache_available = True
            mock_svc.get_cached_candles = AsyncMock(return_value=candles)
            mock_get.return_value = mock_svc

            resp = await client.get(
                "/api/candles", params={"interval": "5m", "limit": 3}
            )
            assert resp.status_code == 200
            body = resp.json()
            assert len(body) == 3
            # Verify candle structure
            assert body[0]["timestamp"] == 1700000000000
            assert body[0]["open"] == 2000.0
            assert body[0]["high"] == 2010.0
            assert body[0]["low"] == 1990.0
            assert body[0]["close"] == 2005.0
            assert body[0]["volume"] == 100.0

    async def test_custom_limit_passed_to_service(self, client: AsyncClient):
        with patch(
            "src.dashboard.backend.routers.candles.get_price_service"
        ) as mock_get:
            mock_svc = AsyncMock()
            mock_svc.binance_connected = True
            mock_svc.cache_available = True
            mock_svc.get_cached_candles = AsyncMock(return_value=[])
            mock_get.return_value = mock_svc

            await client.get("/api/candles", params={"interval": "4h", "limit": 500})
            mock_svc.get_cached_candles.assert_called_once_with("4h", 500)
