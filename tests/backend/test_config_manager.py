"""Unit tests for ConfigManager service."""

import os
import tempfile
from pathlib import Path

import pytest

from src.dashboard.backend.services.config_manager import (
    BOT_PARAM_REGISTRY,
    SENSITIVE_PARAMS,
    ConfigManager,
)


@pytest.fixture
def tmp_env(tmp_path: Path) -> Path:
    """Create a temporary .env file for testing."""
    env_content = """\
# Test config
TRADING_MODE=live
PRIVATE_KEY=secret_key_value
TELEGRAM_BOT_TOKEN=secret_token_value
SWING_BUY_RSI_MAX=35
SWING_BUY_DIST_EMA_PCT=-2.0
SWING_BUY_COOLDOWN_HOURS=4
SWING_BUY_REQUIRE_REJECTION=false
SWING_BUY_MAX_TRANCHES=5
SWING_BUY_TRANCHE_PCT=0.50
SWING_SELL_RSI_MIN=78
SWING_MAX_TRADES_PER_DAY=8
RSI_DIV_PIVOT_BARS=5
RSI_DIV_COOLDOWN_MINUTES=30
MIN_VOLUME_USD_1H=30000
"""
    env_file = tmp_path / ".env"
    env_file.write_text(env_content, encoding="utf-8")
    return tmp_path


@pytest.fixture
def config_manager(tmp_env: Path) -> ConfigManager:
    """Create a ConfigManager pointing to the temp directory."""
    return ConfigManager(project_root=tmp_env)


class TestGetConfig:
    """Tests for ConfigManager.get_config()."""

    def test_returns_params_for_valid_bot(self, config_manager: ConfigManager):
        """get_config returns parameter list for a registered bot."""
        params = config_manager.get_config("accumulator_swing")
        assert len(params) > 0
        # Check that we get ParamMeta objects
        for p in params:
            assert p.name
            assert p.type in ("int", "float", "bool", "str")

    def test_reads_values_from_env(self, config_manager: ConfigManager):
        """get_config reads actual values from .env file."""
        params = config_manager.get_config("accumulator_swing")
        param_map = {p.name: p for p in params}

        assert "SWING_BUY_RSI_MAX" in param_map
        assert param_map["SWING_BUY_RSI_MAX"].value == 35
        assert param_map["SWING_BUY_RSI_MAX"].type == "int"

        assert "SWING_BUY_DIST_EMA_PCT" in param_map
        assert param_map["SWING_BUY_DIST_EMA_PCT"].value == -2.0

    def test_excludes_sensitive_params(self, config_manager: ConfigManager):
        """get_config never returns PRIVATE_KEY or TELEGRAM_BOT_TOKEN."""
        # Check all bots
        for bot_id in BOT_PARAM_REGISTRY:
            params = config_manager.get_config(bot_id)
            param_names = {p.name for p in params}
            assert "PRIVATE_KEY" not in param_names
            assert "TELEGRAM_BOT_TOKEN" not in param_names

    def test_raises_for_unknown_bot(self, config_manager: ConfigManager):
        """get_config raises KeyError for unknown bot_id."""
        with pytest.raises(KeyError, match="not found"):
            config_manager.get_config("nonexistent_bot")

    def test_uses_defaults_for_missing_env_values(self, tmp_path: Path):
        """get_config uses default values when .env doesn't have the key."""
        # Create empty .env
        (tmp_path / ".env").write_text("", encoding="utf-8")
        cm = ConfigManager(project_root=tmp_path)

        params = cm.get_config("accumulator_swing")
        param_map = {p.name: p for p in params}

        # Should use default value
        assert param_map["SWING_BUY_RSI_MAX"].value == 35
        assert param_map["SWING_BUY_RSI_MAX"].default == 35

    def test_bool_parsing(self, config_manager: ConfigManager):
        """get_config correctly parses boolean values from .env."""
        params = config_manager.get_config("accumulator_swing")
        param_map = {p.name: p for p in params}

        assert param_map["SWING_BUY_REQUIRE_REJECTION"].value is False
        assert param_map["SWING_BUY_REQUIRE_REJECTION"].type == "bool"


class TestUpdateConfig:
    """Tests for ConfigManager.update_config()."""

    def test_updates_single_param(self, config_manager: ConfigManager):
        """update_config writes a single parameter to .env."""
        result = config_manager.update_config(
            "accumulator_swing", {"SWING_BUY_RSI_MAX": 40}
        )
        assert result.bot_id == "accumulator_swing"
        assert "SWING_BUY_RSI_MAX" in result.updated_params

        # Verify the value was written
        params = config_manager.get_config("accumulator_swing")
        param_map = {p.name: p for p in params}
        assert param_map["SWING_BUY_RSI_MAX"].value == 40

    def test_updates_multiple_params_atomically(
        self, config_manager: ConfigManager
    ):
        """update_config writes multiple parameters in one atomic operation."""
        result = config_manager.update_config(
            "accumulator_swing",
            {"SWING_BUY_RSI_MAX": 40, "SWING_BUY_COOLDOWN_HOURS": 6},
        )
        assert len(result.updated_params) == 2

        params = config_manager.get_config("accumulator_swing")
        param_map = {p.name: p for p in params}
        assert param_map["SWING_BUY_RSI_MAX"].value == 40
        assert param_map["SWING_BUY_COOLDOWN_HOURS"].value == 6

    def test_rejects_sensitive_params_with_permission_error(
        self, config_manager: ConfigManager
    ):
        """update_config raises PermissionError for sensitive params."""
        with pytest.raises(PermissionError, match="sensitive"):
            config_manager.update_config(
                "accumulator_swing", {"PRIVATE_KEY": "new_key"}
            )

    def test_rejects_out_of_range_value(self, config_manager: ConfigManager):
        """update_config raises ValueError for out-of-range values."""
        with pytest.raises(ValueError):
            config_manager.update_config(
                "accumulator_swing", {"SWING_BUY_RSI_MAX": 100}
            )

    def test_rejects_wrong_type(self, config_manager: ConfigManager):
        """update_config raises ValueError for wrong type."""
        with pytest.raises(ValueError):
            config_manager.update_config(
                "accumulator_swing", {"SWING_BUY_RSI_MAX": "not_a_number"}
            )

    def test_rejects_entire_batch_on_single_failure(
        self, config_manager: ConfigManager
    ):
        """If one param fails validation, no params are written."""
        # First set a known value
        config_manager.update_config(
            "accumulator_swing", {"SWING_BUY_RSI_MAX": 35}
        )

        # Try to update with one valid and one invalid param
        with pytest.raises(ValueError):
            config_manager.update_config(
                "accumulator_swing",
                {
                    "SWING_BUY_RSI_MAX": 40,  # valid
                    "SWING_BUY_COOLDOWN_HOURS": 999,  # invalid (max 48)
                },
            )

        # Verify the valid param was NOT written (atomicity)
        params = config_manager.get_config("accumulator_swing")
        param_map = {p.name: p for p in params}
        assert param_map["SWING_BUY_RSI_MAX"].value == 35

    def test_raises_for_unknown_bot(self, config_manager: ConfigManager):
        """update_config raises KeyError for unknown bot_id."""
        with pytest.raises(KeyError, match="not found"):
            config_manager.update_config(
                "nonexistent_bot", {"SOME_PARAM": 42}
            )

    def test_reload_not_confirmed(self, config_manager: ConfigManager):
        """update_config returns warning when reload is not confirmed."""
        result = config_manager.update_config(
            "accumulator_swing", {"SWING_BUY_RSI_MAX": 40}
        )
        assert result.reload_confirmed is False
        assert result.warning is not None
        assert "reload" in result.warning.lower()

    def test_preserves_env_structure(self, config_manager: ConfigManager, tmp_env: Path):
        """update_config preserves comments and other values in .env."""
        config_manager.update_config(
            "accumulator_swing", {"SWING_BUY_RSI_MAX": 42}
        )

        env_content = (tmp_env / ".env").read_text(encoding="utf-8")
        # Comments should be preserved
        assert "# Test config" in env_content
        # Other values should be preserved
        assert "TRADING_MODE=live" in env_content
        # Updated value should be present
        assert "SWING_BUY_RSI_MAX=42" in env_content

    def test_rejects_unknown_parameter(self, config_manager: ConfigManager):
        """update_config rejects parameters not in the bot's registry."""
        with pytest.raises(ValueError):
            config_manager.update_config(
                "accumulator_swing", {"NONEXISTENT_PARAM": 42}
            )


class TestSensitiveParams:
    """Tests specifically for sensitive parameter handling."""

    def test_sensitive_params_defined(self):
        """SENSITIVE_PARAMS contains expected values."""
        assert "PRIVATE_KEY" in SENSITIVE_PARAMS
        assert "TELEGRAM_BOT_TOKEN" in SENSITIVE_PARAMS

    def test_sensitive_params_is_frozenset(self):
        """SENSITIVE_PARAMS is immutable."""
        assert isinstance(SENSITIVE_PARAMS, frozenset)


class TestAtomicWrite:
    """Tests for atomic write behavior."""

    def test_no_tmp_file_left_after_success(
        self, config_manager: ConfigManager, tmp_env: Path
    ):
        """After successful update, no .env.tmp file remains."""
        config_manager.update_config(
            "accumulator_swing", {"SWING_BUY_RSI_MAX": 40}
        )
        assert not (tmp_env / ".env.tmp").exists()

    def test_original_preserved_on_missing_env(self, tmp_path: Path):
        """ConfigManager handles missing .env gracefully."""
        # No .env file exists
        cm = ConfigManager(project_root=tmp_path)
        # Should still be able to write (creates new .env)
        result = cm.update_config(
            "accumulator_swing", {"SWING_BUY_RSI_MAX": 40}
        )
        assert "SWING_BUY_RSI_MAX" in result.updated_params
        # .env should now exist
        assert (tmp_path / ".env").exists()
