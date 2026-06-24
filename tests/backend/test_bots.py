"""Tests for the bots router — status, start/stop, and config endpoints."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from src.dashboard.backend.models.bot import BotInfo, BotStatus
from src.dashboard.backend.models.config import ConfigUpdateResult, ParamMeta
from src.dashboard.backend.routers.bots import router as bots_router


@pytest.fixture
def app():
    """Create a minimal FastAPI app with only the bots router."""
    app = FastAPI()
    app.include_router(bots_router)
    return app


@pytest.fixture
async def client(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


def _make_bot_info(bot_id: str = "accumulator_swing", status: BotStatus = BotStatus.STOPPED) -> BotInfo:
    return BotInfo(
        bot_id=bot_id,
        name="Accumulator Swing",
        status=status,
        uptime_seconds=0,
        last_activity=None,
        mode="paper",
        error_reason=None,
    )


class TestGetAllBots:
    """Tests for GET /api/bots."""

    async def test_returns_200(self, client: AsyncClient):
        mock_manager = AsyncMock()
        mock_manager.get_all_statuses.return_value = [
            _make_bot_info("accumulator_swing"),
            _make_bot_info("alerts"),
        ]
        with patch("src.dashboard.backend.routers.bots.get_bot_manager", return_value=mock_manager):
            resp = await client.get("/api/bots")
        assert resp.status_code == 200

    async def test_returns_list_of_bot_info(self, client: AsyncClient):
        mock_manager = AsyncMock()
        mock_manager.get_all_statuses.return_value = [
            _make_bot_info("accumulator_swing"),
        ]
        with patch("src.dashboard.backend.routers.bots.get_bot_manager", return_value=mock_manager):
            resp = await client.get("/api/bots")
        body = resp.json()
        assert isinstance(body, list)
        assert len(body) == 1
        assert body[0]["bot_id"] == "accumulator_swing"
        assert body[0]["status"] == "stopped"


class TestStartBot:
    """Tests for POST /api/bots/{bot_id}/start."""

    async def test_start_success_returns_200(self, client: AsyncClient):
        info = _make_bot_info("accumulator_swing", BotStatus.RUNNING)
        mock_manager = AsyncMock()
        mock_manager.start_bot.return_value = info
        with patch("src.dashboard.backend.routers.bots.get_bot_manager", return_value=mock_manager):
            resp = await client.post("/api/bots/accumulator_swing/start")
        assert resp.status_code == 200
        body = resp.json()
        assert body["bot_id"] == "accumulator_swing"
        assert body["status"] == "running"

    async def test_start_not_found_returns_404(self, client: AsyncClient):
        mock_manager = AsyncMock()
        mock_manager.start_bot.side_effect = KeyError("Bot 'invalid_bot' not found in registry")
        with patch("src.dashboard.backend.routers.bots.get_bot_manager", return_value=mock_manager):
            resp = await client.post("/api/bots/invalid_bot/start")
        assert resp.status_code == 404

    async def test_start_already_running_returns_409(self, client: AsyncClient):
        mock_manager = AsyncMock()
        mock_manager.start_bot.side_effect = RuntimeError("Bot 'accumulator_swing' is already running")
        with patch("src.dashboard.backend.routers.bots.get_bot_manager", return_value=mock_manager):
            resp = await client.post("/api/bots/accumulator_swing/start")
        assert resp.status_code == 409

    async def test_start_os_error_returns_500(self, client: AsyncClient):
        mock_manager = AsyncMock()
        mock_manager.start_bot.side_effect = OSError("Batch file not found")
        with patch("src.dashboard.backend.routers.bots.get_bot_manager", return_value=mock_manager):
            resp = await client.post("/api/bots/accumulator_swing/start")
        assert resp.status_code == 500


class TestStopBot:
    """Tests for POST /api/bots/{bot_id}/stop."""

    async def test_stop_success_returns_200(self, client: AsyncClient):
        info = _make_bot_info("accumulator_swing", BotStatus.STOPPED)
        mock_manager = AsyncMock()
        mock_manager.stop_bot.return_value = info
        with patch("src.dashboard.backend.routers.bots.get_bot_manager", return_value=mock_manager):
            resp = await client.post("/api/bots/accumulator_swing/stop")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "stopped"

    async def test_stop_not_found_returns_404(self, client: AsyncClient):
        mock_manager = AsyncMock()
        mock_manager.stop_bot.side_effect = KeyError("Bot 'invalid_bot' not found")
        with patch("src.dashboard.backend.routers.bots.get_bot_manager", return_value=mock_manager):
            resp = await client.post("/api/bots/invalid_bot/stop")
        assert resp.status_code == 404

    async def test_stop_already_stopped_returns_409(self, client: AsyncClient):
        mock_manager = AsyncMock()
        mock_manager.stop_bot.side_effect = RuntimeError("Bot 'accumulator_swing' is already stopped")
        with patch("src.dashboard.backend.routers.bots.get_bot_manager", return_value=mock_manager):
            resp = await client.post("/api/bots/accumulator_swing/stop")
        assert resp.status_code == 409

    async def test_stop_os_error_returns_500(self, client: AsyncClient):
        mock_manager = AsyncMock()
        mock_manager.stop_bot.side_effect = OSError("Access denied")
        with patch("src.dashboard.backend.routers.bots.get_bot_manager", return_value=mock_manager):
            resp = await client.post("/api/bots/accumulator_swing/stop")
        assert resp.status_code == 500


class TestGetBotConfig:
    """Tests for GET /api/bots/{bot_id}/config."""

    async def test_get_config_returns_200(self, client: AsyncClient):
        mock_config = MagicMock()
        mock_config.get_config.return_value = [
            ParamMeta(
                name="SWING_BUY_RSI_MAX",
                type="int",
                value=35,
                default=35,
                min=10,
                max=50,
                description="Maximum RSI threshold for buy signal",
            )
        ]
        with patch("src.dashboard.backend.routers.bots.get_config_manager", return_value=mock_config):
            resp = await client.get("/api/bots/accumulator_swing/config")
        assert resp.status_code == 200
        body = resp.json()
        assert isinstance(body, list)
        assert len(body) == 1
        assert body[0]["name"] == "SWING_BUY_RSI_MAX"
        assert body[0]["type"] == "int"
        assert body[0]["value"] == 35

    async def test_get_config_not_found_returns_404(self, client: AsyncClient):
        mock_config = MagicMock()
        mock_config.get_config.side_effect = KeyError("Bot 'invalid_bot' not found")
        with patch("src.dashboard.backend.routers.bots.get_config_manager", return_value=mock_config):
            resp = await client.get("/api/bots/invalid_bot/config")
        assert resp.status_code == 404


class TestUpdateBotConfig:
    """Tests for PUT /api/bots/{bot_id}/config."""

    async def test_update_config_returns_200(self, client: AsyncClient):
        mock_config = MagicMock()
        mock_config.update_config.return_value = ConfigUpdateResult(
            bot_id="accumulator_swing",
            updated_params=["SWING_BUY_RSI_MAX"],
            reload_confirmed=False,
            warning="Configuration saved but bot 'accumulator_swing' did not confirm reload",
        )
        with patch("src.dashboard.backend.routers.bots.get_config_manager", return_value=mock_config):
            resp = await client.put(
                "/api/bots/accumulator_swing/config",
                json={"SWING_BUY_RSI_MAX": 40},
            )
        assert resp.status_code == 200
        body = resp.json()
        assert body["bot_id"] == "accumulator_swing"
        assert body["updated_params"] == ["SWING_BUY_RSI_MAX"]
        assert body["reload_confirmed"] is False

    async def test_update_config_not_found_returns_404(self, client: AsyncClient):
        mock_config = MagicMock()
        mock_config.update_config.side_effect = KeyError("Bot 'invalid_bot' not found")
        with patch("src.dashboard.backend.routers.bots.get_config_manager", return_value=mock_config):
            resp = await client.put(
                "/api/bots/invalid_bot/config",
                json={"SOME_PARAM": 10},
            )
        assert resp.status_code == 404

    async def test_update_config_sensitive_param_returns_403(self, client: AsyncClient):
        mock_config = MagicMock()
        mock_config.update_config.side_effect = PermissionError(
            "Cannot modify sensitive parameters: ['PRIVATE_KEY']"
        )
        with patch("src.dashboard.backend.routers.bots.get_config_manager", return_value=mock_config):
            resp = await client.put(
                "/api/bots/accumulator_swing/config",
                json={"PRIVATE_KEY": "secret"},
            )
        assert resp.status_code == 403

    async def test_update_config_validation_error_returns_422(self, client: AsyncClient):
        mock_config = MagicMock()
        mock_config.update_config.side_effect = ValueError(
            [{"name": "SWING_BUY_RSI_MAX", "value": 999, "reason": "out_of_range", "min": 10, "max": 50}]
        )
        with patch("src.dashboard.backend.routers.bots.get_config_manager", return_value=mock_config):
            resp = await client.put(
                "/api/bots/accumulator_swing/config",
                json={"SWING_BUY_RSI_MAX": 999},
            )
        assert resp.status_code == 422

    async def test_update_config_os_error_returns_500(self, client: AsyncClient):
        mock_config = MagicMock()
        mock_config.update_config.side_effect = OSError("Failed to save configuration")
        with patch("src.dashboard.backend.routers.bots.get_config_manager", return_value=mock_config):
            resp = await client.put(
                "/api/bots/accumulator_swing/config",
                json={"SWING_BUY_RSI_MAX": 40},
            )
        assert resp.status_code == 500
