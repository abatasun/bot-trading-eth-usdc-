"""Tests for the Bot Manager service."""

import asyncio
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.dashboard.backend.models.bot import BotInfo, BotStatus
from src.dashboard.backend.services.bot_manager import (
    BOT_REGISTRY,
    BotConfig,
    BotManager,
    BotProcess,
)


@pytest.fixture
def bot_manager(tmp_path: Path) -> BotManager:
    """Create a BotManager with a temporary project root."""
    return BotManager(project_root=tmp_path)


class TestBotRegistry:
    """Tests for the BOT_REGISTRY configuration."""

    def test_registry_has_6_bots(self):
        assert len(BOT_REGISTRY) == 6

    def test_registry_contains_expected_bot_ids(self):
        expected = {
            "accumulator_swing",
            "bottom_detector_multi",
            "bottom_detector_macro",
            "rsi_divergence",
            "alerts",
            "monitor_daemon",
        }
        assert set(BOT_REGISTRY.keys()) == expected

    def test_accumulator_swing_config(self):
        config = BOT_REGISTRY["accumulator_swing"]
        assert config.name == "Accumulator Swing"
        assert config.bat_file == "accumulator_run.bat"
        assert config.state_file == "logs/accumulator_state.json"
        assert config.mode == "paper"

    def test_bottom_detector_multi_config(self):
        config = BOT_REGISTRY["bottom_detector_multi"]
        assert config.name == "Bottom Detector Multi"
        assert config.bat_file == "bottom_detector_multi.bat"
        assert config.state_file == "logs/bottom_detector_state_eth.json"
        assert config.mode == "live"

    def test_bottom_detector_macro_config(self):
        config = BOT_REGISTRY["bottom_detector_macro"]
        assert config.name == "Bottom Detector Macro"
        assert config.bat_file == "bottom_detector_macro.bat"
        assert config.state_file == "logs/macro_bottom_state_eth.json"
        assert config.mode == "live"

    def test_rsi_divergence_config(self):
        config = BOT_REGISTRY["rsi_divergence"]
        assert config.name == "RSI Divergence"
        assert config.bat_file == "rsi_divergence_run.bat"
        assert config.state_file == "logs/rsi_divergence_state.json"
        assert config.mode == "paper"

    def test_alerts_config(self):
        config = BOT_REGISTRY["alerts"]
        assert config.name == "Alerts"
        assert config.bat_file == "alerts.bat"
        assert config.state_file is None
        assert config.mode == "live"

    def test_monitor_daemon_config(self):
        config = BOT_REGISTRY["monitor_daemon"]
        assert config.name == "Monitor Daemon"
        assert config.bat_file == "monitor_daemon.bat"
        assert config.state_file is None
        assert config.mode == "live"

    def test_all_bots_have_bat_file(self):
        for bot_id, config in BOT_REGISTRY.items():
            assert config.bat_file.endswith(".bat"), f"{bot_id} bat_file must end with .bat"

    def test_all_bots_have_valid_mode(self):
        for bot_id, config in BOT_REGISTRY.items():
            assert config.mode in ("paper", "live"), f"{bot_id} mode must be paper or live"


class TestGetAllStatuses:
    """Tests for BotManager.get_all_statuses()."""

    async def test_returns_list_of_bot_info(self, bot_manager: BotManager):
        statuses = await bot_manager.get_all_statuses()
        assert isinstance(statuses, list)
        assert len(statuses) == 6

    async def test_all_bots_initially_stopped(self, bot_manager: BotManager):
        statuses = await bot_manager.get_all_statuses()
        for info in statuses:
            assert info.status == BotStatus.STOPPED

    async def test_returns_correct_bot_ids(self, bot_manager: BotManager):
        statuses = await bot_manager.get_all_statuses()
        bot_ids = {info.bot_id for info in statuses}
        assert bot_ids == set(BOT_REGISTRY.keys())

    async def test_returns_correct_names(self, bot_manager: BotManager):
        statuses = await bot_manager.get_all_statuses()
        for info in statuses:
            expected_name = BOT_REGISTRY[info.bot_id].name
            assert info.name == expected_name

    async def test_returns_correct_modes(self, bot_manager: BotManager):
        statuses = await bot_manager.get_all_statuses()
        for info in statuses:
            expected_mode = BOT_REGISTRY[info.bot_id].mode
            assert info.mode == expected_mode

    async def test_stopped_bots_have_zero_uptime(self, bot_manager: BotManager):
        statuses = await bot_manager.get_all_statuses()
        for info in statuses:
            assert info.uptime_seconds == 0


class TestStartBot:
    """Tests for BotManager.start_bot()."""

    async def test_start_unknown_bot_raises_key_error(self, bot_manager: BotManager):
        with pytest.raises(KeyError, match="not found"):
            await bot_manager.start_bot("nonexistent_bot")

    async def test_start_missing_bat_file_raises_os_error(self, bot_manager: BotManager):
        # tmp_path won't have the .bat file
        with pytest.raises(OSError, match="Batch file not found"):
            await bot_manager.start_bot("accumulator_swing")

    async def test_start_already_running_raises_runtime_error(self, bot_manager: BotManager):
        # Simulate a running process
        bot_manager._processes["alerts"].pid = 99999
        with patch("src.dashboard.backend.services.bot_manager.BotManager._is_process_alive", return_value=True):
            with pytest.raises(RuntimeError, match="already running"):
                await bot_manager.start_bot("alerts")


class TestStopBot:
    """Tests for BotManager.stop_bot()."""

    async def test_stop_unknown_bot_raises_key_error(self, bot_manager: BotManager):
        with pytest.raises(KeyError, match="not found"):
            await bot_manager.stop_bot("nonexistent_bot")

    async def test_stop_already_stopped_raises_runtime_error(self, bot_manager: BotManager):
        with pytest.raises(RuntimeError, match="already stopped"):
            await bot_manager.stop_bot("alerts")

    async def test_stop_bot_with_dead_pid_raises_runtime_error(self, bot_manager: BotManager):
        # PID recorded but process is dead
        bot_manager._processes["alerts"].pid = 99999
        with patch("src.dashboard.backend.services.bot_manager.BotManager._is_process_alive", return_value=False):
            with pytest.raises(RuntimeError, match="already stopped"):
                await bot_manager.stop_bot("alerts")


class TestBuildBotInfo:
    """Tests for BotManager._build_bot_info()."""

    def test_stopped_bot_info(self, bot_manager: BotManager):
        config = BOT_REGISTRY["alerts"]
        info = bot_manager._build_bot_info("alerts", config)
        assert info.bot_id == "alerts"
        assert info.name == "Alerts"
        assert info.status == BotStatus.STOPPED
        assert info.uptime_seconds == 0
        assert info.mode == "live"
        assert info.error_reason is None

    def test_running_bot_has_uptime(self, bot_manager: BotManager):
        bot_manager._processes["alerts"].pid = 12345
        bot_manager._processes["alerts"].start_time = time.time() - 60
        config = BOT_REGISTRY["alerts"]
        with patch("src.dashboard.backend.services.bot_manager.BotManager._is_process_alive", return_value=True):
            info = bot_manager._build_bot_info("alerts", config)
        assert info.status == BotStatus.RUNNING
        assert info.uptime_seconds >= 59

    def test_unknown_status_when_pid_dead(self, bot_manager: BotManager):
        bot_manager._processes["alerts"].pid = 12345
        bot_manager._processes["alerts"].start_time = time.time() - 60
        config = BOT_REGISTRY["alerts"]
        with patch("src.dashboard.backend.services.bot_manager.BotManager._is_process_alive", return_value=False):
            info = bot_manager._build_bot_info("alerts", config)
        assert info.status == BotStatus.UNKNOWN
        assert info.error_reason is not None

    def test_last_activity_from_state_file(self, bot_manager: BotManager, tmp_path: Path):
        # Create a state file
        logs_dir = tmp_path / "logs"
        logs_dir.mkdir()
        state_file = logs_dir / "accumulator_state.json"
        state_file.write_text("{}")

        config = BOT_REGISTRY["accumulator_swing"]
        info = bot_manager._build_bot_info("accumulator_swing", config)
        assert info.last_activity is not None
        assert info.last_activity > 0

    def test_last_activity_none_when_no_state_file(self, bot_manager: BotManager):
        config = BOT_REGISTRY["alerts"]  # state_file is None
        info = bot_manager._build_bot_info("alerts", config)
        assert info.last_activity is None


class TestMonitorLoop:
    """Tests for the background monitoring task."""

    async def test_start_creates_monitor_task(self, bot_manager: BotManager):
        await bot_manager.start()
        assert bot_manager._monitor_task is not None
        assert not bot_manager._monitor_task.done()
        await bot_manager.stop()

    async def test_stop_cancels_monitor_task(self, bot_manager: BotManager):
        await bot_manager.start()
        await bot_manager.stop()
        assert bot_manager._monitor_task is None

    async def test_broadcast_on_status_change(self, bot_manager: BotManager):
        """Verify that status changes trigger broadcasts."""
        ws_mock = AsyncMock()
        bot_manager._subscribers.add(ws_mock)

        # Simulate a status change
        info = BotInfo(
            bot_id="alerts",
            name="Alerts",
            status=BotStatus.RUNNING,
            uptime_seconds=10,
            last_activity=None,
            mode="live",
            error_reason=None,
        )
        await bot_manager._broadcast_status(info)

        ws_mock.send_json.assert_called_once()
        call_data = ws_mock.send_json.call_args[0][0]
        assert call_data["type"] == "bot_update"
        assert call_data["data"]["bot_id"] == "alerts"
        assert call_data["data"]["status"] == "running"

    async def test_dead_subscribers_removed(self, bot_manager: BotManager):
        """Verify that dead WebSocket connections are cleaned up."""
        ws_mock = AsyncMock()
        ws_mock.send_json.side_effect = Exception("connection closed")
        bot_manager._subscribers.add(ws_mock)

        info = BotInfo(
            bot_id="alerts",
            name="Alerts",
            status=BotStatus.STOPPED,
            uptime_seconds=0,
            last_activity=None,
            mode="live",
            error_reason=None,
        )
        await bot_manager._broadcast_status(info)

        assert ws_mock not in bot_manager._subscribers
