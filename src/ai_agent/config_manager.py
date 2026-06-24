"""Configuration manager for the Trading Decision Agent.

Handles loading, validation, hot-reload detection, and default creation
of the JSON config file at config/ai_agent_config.json.

Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.6
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .models import AgentConfig

logger = logging.getLogger(__name__)

# Default config path relative to project root
DEFAULT_CONFIG_PATH = Path("config/ai_agent_config.json")


class ConfigManager:
    """Manage agent configuration with hot-reload support.

    Loads configuration from a JSON file, validates it against
    AgentConfig rules, and supports hot-reload by checking file
    modification time at most every 60 seconds.
    """

    def __init__(self, path: Path = DEFAULT_CONFIG_PATH) -> None:
        self._path = path
        self._config: AgentConfig | None = None
        self._last_mtime: float = 0.0
        self._last_check_ts: float = 0.0

    @property
    def config(self) -> AgentConfig:
        """Return the current valid config, loading if needed."""
        if self._config is None:
            return self.load()
        return self._config

    def load(self) -> AgentConfig:
        """Load and validate config. Creates default if missing.

        Returns:
            The validated AgentConfig instance.

        Raises:
            ValueError: If the config file exists but is invalid and
                        there is no previous valid config to fall back to.
        """
        if not self._path.exists():
            self._create_default()

        try:
            raw = self._read_file()
        except (json.JSONDecodeError, OSError) as exc:
            if self._config is not None:
                logger.error(
                    "Failed to read config file %s: %s. "
                    "Retaining previous valid configuration.",
                    self._path,
                    exc,
                )
                return self._config
            raise ValueError(
                f"Config file {self._path} is unreadable and no previous "
                f"config exists: {exc}"
            ) from exc

        new_config = self._validate(raw)
        if new_config is None:
            # Validation failed — keep previous config if available
            if self._config is not None:
                logger.error(
                    "New config at %s is invalid. "
                    "Retaining previous valid configuration.",
                    self._path,
                )
                return self._config
            raise ValueError(
                f"Config file {self._path} contains invalid values "
                f"and no previous config exists."
            )

        # Log changes if we had a previous config
        if self._config is not None:
            self._log_changes(self._config, new_config)

        self._config = new_config
        self._last_mtime = self._get_mtime()
        self._last_check_ts = time.time()
        logger.info("Configuration loaded from %s", self._path)
        return self._config

    def check_reload(self) -> bool:
        """Check if config file changed; reload if valid.

        Only checks the file modification time at most once every
        60 seconds to avoid excessive filesystem access.

        Returns:
            True if the configuration was successfully reloaded,
            False otherwise (no change or invalid new config).
        """
        now = time.time()

        # Only check every 60 seconds (Requirement 6.3)
        if now - self._last_check_ts < 60.0:
            return False

        self._last_check_ts = now

        if not self._path.exists():
            return False

        current_mtime = self._get_mtime()
        if current_mtime == self._last_mtime:
            return False

        # File has changed — attempt reload
        logger.info("Config file change detected at %s", self._path)
        previous_config = self._config

        try:
            raw = self._read_file()
        except (json.JSONDecodeError, OSError) as exc:
            logger.error(
                "Failed to read modified config file %s: %s. "
                "Retaining previous valid configuration.",
                self._path,
                exc,
            )
            return False

        new_config = self._validate(raw)
        if new_config is None:
            logger.error(
                "Modified config at %s is invalid. "
                "Retaining previous valid configuration.",
                self._path,
            )
            return False

        # Valid new config — apply it
        if previous_config is not None:
            self._log_changes(previous_config, new_config)

        self._config = new_config
        self._last_mtime = current_mtime
        logger.info("Configuration reloaded successfully from %s", self._path)
        return True

    def _validate(self, raw: dict[str, Any]) -> AgentConfig | None:
        """Validate config values. Returns None if invalid.

        Attempts to construct an AgentConfig from the raw dict.
        AgentConfig.__post_init__ performs validation and raises
        ValueError on invalid values.
        """
        try:
            config = AgentConfig(**raw)
            return config
        except (ValueError, TypeError) as exc:
            logger.error("Config validation failed: %s", exc)
            return None

    def _create_default(self) -> None:
        """Create the config file with default values.

        Creates the parent directory if it doesn't exist.
        Requirement 6.5: create with defaults if missing.
        """
        self._path.parent.mkdir(parents=True, exist_ok=True)

        default_config = AgentConfig()
        config_dict = asdict(default_config)

        with open(self._path, "w", encoding="utf-8") as f:
            json.dump(config_dict, f, indent=2)

        logger.info(
            "Configuration file not found. Created default config at %s",
            self._path,
        )

    def _read_file(self) -> dict[str, Any]:
        """Read and parse the JSON config file."""
        with open(self._path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError(f"Config file must contain a JSON object, got {type(data)}")
        return data

    def _get_mtime(self) -> float:
        """Get the file modification time."""
        try:
            return os.path.getmtime(self._path)
        except OSError:
            return 0.0

    def _log_changes(self, old: AgentConfig, new: AgentConfig) -> None:
        """Log configuration changes with previous and new values.

        Requirement 6.6: log every config change for audit.
        """
        old_dict = asdict(old)
        new_dict = asdict(new)

        changes: list[str] = []
        for key in new_dict:
            if old_dict.get(key) != new_dict[key]:
                changes.append(
                    f"  {key}: {old_dict.get(key)!r} -> {new_dict[key]!r}"
                )

        if changes:
            logger.info(
                "Configuration changed:\n%s",
                "\n".join(changes),
            )
        else:
            logger.info("Configuration reloaded with no changes.")
