"""Unit tests for the ConfigManager class.

Tests config loading, default creation, validation, hot-reload,
and change logging behavior.
"""

import json
import time
from pathlib import Path

import pytest

from src.ai_agent.config_manager import ConfigManager
from src.ai_agent.models import AgentConfig


@pytest.fixture
def tmp_config_path(tmp_path: Path) -> Path:
    """Return a temporary config file path."""
    return tmp_path / "config" / "ai_agent_config.json"


@pytest.fixture
def valid_config_dict() -> dict:
    """Return a valid config dictionary."""
    return {
        "signal_weights": {
            "regime_detector": 0.20,
            "bottom_detector_multi": 0.20,
            "bottom_detector_macro": 0.10,
            "rsi_divergence": 0.20,
            "ml_classifier": 0.15,
            "price_action": 0.15,
        },
        "buy_threshold": 0.6,
        "sell_threshold": 0.6,
        "buy_cooldown_sec": 3600,
        "sell_cooldown_sec": 7200,
        "min_size_pct": 5.0,
        "max_size_pct": 25.0,
        "absolute_max_pct": 30.0,
        "min_trade_usd": 10.0,
        "volatile_size_reduction": 0.30,
        "trending_up_buy_boost": 0.20,
        "confluence_bonus_pct": 0.20,
        "high_exposure_threshold": 70.0,
        "low_exposure_threshold": 30.0,
        "high_exposure_buy_reduction": 0.50,
        "high_exposure_sell_boost": 0.25,
        "low_exposure_buy_boost": 0.25,
        "low_exposure_sell_reduction": 0.50,
        "eval_interval_sec": 900,
        "weight_reduction_threshold": 0.40,
        "weight_boost_threshold": 0.60,
        "weight_reduction_factor": 0.50,
        "weight_boost_factor": 0.25,
        "max_weight_multiplier": 2.0,
    }


class TestConfigManagerLoad:
    """Tests for ConfigManager.load()."""

    def test_creates_default_config_if_missing(self, tmp_config_path: Path):
        """Requirement 6.5: create default config if file doesn't exist."""
        manager = ConfigManager(path=tmp_config_path)
        config = manager.load()

        assert tmp_config_path.exists()
        assert isinstance(config, AgentConfig)
        # Verify default weights sum to 1.0
        assert abs(sum(config.signal_weights.values()) - 1.0) < 0.01

    def test_loads_valid_config_from_file(
        self, tmp_config_path: Path, valid_config_dict: dict
    ):
        """Requirement 6.1: load config from JSON file."""
        tmp_config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp_config_path, "w") as f:
            json.dump(valid_config_dict, f)

        manager = ConfigManager(path=tmp_config_path)
        config = manager.load()

        assert config.buy_threshold == 0.6
        assert config.sell_threshold == 0.6
        assert config.buy_cooldown_sec == 3600

    def test_rejects_invalid_weights_sum(
        self, tmp_config_path: Path, valid_config_dict: dict
    ):
        """Requirement 6.4: reject config with weights not summing to 1.0."""
        valid_config_dict["signal_weights"]["regime_detector"] = 0.90
        tmp_config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp_config_path, "w") as f:
            json.dump(valid_config_dict, f)

        manager = ConfigManager(path=tmp_config_path)
        with pytest.raises(ValueError, match="invalid values"):
            manager.load()

    def test_rejects_threshold_out_of_range(
        self, tmp_config_path: Path, valid_config_dict: dict
    ):
        """Requirement 6.4: reject config with threshold outside [0.0, 1.0]."""
        valid_config_dict["buy_threshold"] = 1.5
        tmp_config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp_config_path, "w") as f:
            json.dump(valid_config_dict, f)

        manager = ConfigManager(path=tmp_config_path)
        with pytest.raises(ValueError):
            manager.load()

    def test_rejects_negative_cooldown(
        self, tmp_config_path: Path, valid_config_dict: dict
    ):
        """Requirement 6.4: reject config with negative cooldown."""
        valid_config_dict["buy_cooldown_sec"] = -100
        tmp_config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp_config_path, "w") as f:
            json.dump(valid_config_dict, f)

        manager = ConfigManager(path=tmp_config_path)
        with pytest.raises(ValueError):
            manager.load()

    def test_retains_previous_config_on_invalid_reload(
        self, tmp_config_path: Path, valid_config_dict: dict
    ):
        """Requirement 6.4: retain previous valid config on invalid new config."""
        tmp_config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp_config_path, "w") as f:
            json.dump(valid_config_dict, f)

        manager = ConfigManager(path=tmp_config_path)
        config = manager.load()
        assert config.buy_threshold == 0.6

        # Now write invalid config
        valid_config_dict["buy_threshold"] = 2.0
        with open(tmp_config_path, "w") as f:
            json.dump(valid_config_dict, f)

        # Reload should retain previous
        config2 = manager.load()
        assert config2.buy_threshold == 0.6

    def test_rejects_invalid_json(self, tmp_config_path: Path):
        """Requirement 6.4: reject malformed JSON."""
        tmp_config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp_config_path, "w") as f:
            f.write("not valid json {{{")

        manager = ConfigManager(path=tmp_config_path)
        with pytest.raises(ValueError, match="unreadable"):
            manager.load()


class TestConfigManagerHotReload:
    """Tests for ConfigManager.check_reload()."""

    def test_no_reload_within_60_seconds(
        self, tmp_config_path: Path, valid_config_dict: dict
    ):
        """Requirement 6.3: only check file every 60 seconds."""
        tmp_config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp_config_path, "w") as f:
            json.dump(valid_config_dict, f)

        manager = ConfigManager(path=tmp_config_path)
        manager.load()

        # Immediately calling check_reload should not trigger
        result = manager.check_reload()
        assert result is False

    def test_reload_detects_file_change(
        self, tmp_config_path: Path, valid_config_dict: dict
    ):
        """Requirement 6.3: detect config change and reload."""
        tmp_config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp_config_path, "w") as f:
            json.dump(valid_config_dict, f)

        manager = ConfigManager(path=tmp_config_path)
        manager.load()

        # Simulate time passing (bypass 60s check)
        manager._last_check_ts = time.time() - 61

        # Modify config
        valid_config_dict["buy_threshold"] = 0.7
        with open(tmp_config_path, "w") as f:
            json.dump(valid_config_dict, f)

        result = manager.check_reload()
        assert result is True
        assert manager.config.buy_threshold == 0.7

    def test_reload_rejects_invalid_change(
        self, tmp_config_path: Path, valid_config_dict: dict
    ):
        """Requirement 6.4: reject invalid config on reload, keep previous."""
        tmp_config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp_config_path, "w") as f:
            json.dump(valid_config_dict, f)

        manager = ConfigManager(path=tmp_config_path)
        manager.load()

        # Simulate time passing
        manager._last_check_ts = time.time() - 61

        # Write invalid config
        valid_config_dict["sell_threshold"] = -0.5
        with open(tmp_config_path, "w") as f:
            json.dump(valid_config_dict, f)

        result = manager.check_reload()
        assert result is False
        # Previous valid config retained
        assert manager.config.sell_threshold == 0.6


class TestConfigManagerValidate:
    """Tests for ConfigManager._validate()."""

    def test_validate_returns_config_for_valid_input(self, valid_config_dict: dict):
        """Valid config dict produces AgentConfig."""
        manager = ConfigManager(path=Path("dummy"))
        result = manager._validate(valid_config_dict)
        assert result is not None
        assert isinstance(result, AgentConfig)

    def test_validate_returns_none_for_bad_weights(self, valid_config_dict: dict):
        """Weights not summing to 1.0 returns None."""
        valid_config_dict["signal_weights"]["regime_detector"] = 0.99
        manager = ConfigManager(path=Path("dummy"))
        result = manager._validate(valid_config_dict)
        assert result is None

    def test_validate_returns_none_for_bad_threshold(self, valid_config_dict: dict):
        """Threshold > 1.0 returns None."""
        valid_config_dict["buy_threshold"] = 1.1
        manager = ConfigManager(path=Path("dummy"))
        result = manager._validate(valid_config_dict)
        assert result is None

    def test_validate_returns_none_for_negative_cooldown(
        self, valid_config_dict: dict
    ):
        """Negative cooldown returns None."""
        valid_config_dict["sell_cooldown_sec"] = -1
        manager = ConfigManager(path=Path("dummy"))
        result = manager._validate(valid_config_dict)
        assert result is None
