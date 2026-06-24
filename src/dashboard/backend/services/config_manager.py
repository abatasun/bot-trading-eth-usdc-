"""Config Manager — reads/writes bot configuration from .env file with validation."""

import asyncio
import logging
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.dashboard.backend.models.config import ConfigUpdateResult, ParamMeta

logger = logging.getLogger(__name__)

# Project root: the directory containing the .env file
PROJECT_ROOT = Path(__file__).resolve().parents[4]

# Sensitive parameters that must NEVER appear in GET responses
# and must be rejected with 403 on PUT
SENSITIVE_PARAMS = frozenset({"PRIVATE_KEY", "TELEGRAM_BOT_TOKEN"})


@dataclass
class ParamDefinition:
    """Definition of a bot configuration parameter."""

    env_key: str  # The key in .env file
    type: str  # "int", "float", "bool", "str"
    default: str | int | float | bool
    min: float | None = None
    max: float | None = None
    description: str = ""


# Registry mapping bot_id to its parameter definitions
BOT_PARAM_REGISTRY: dict[str, list[ParamDefinition]] = {
    "accumulator_swing": [
        ParamDefinition(
            env_key="SWING_BUY_RSI_MAX",
            type="int",
            default=35,
            min=10,
            max=50,
            description="Maximum RSI threshold for buy signal (oversold level)",
        ),
        ParamDefinition(
            env_key="SWING_BUY_DIST_EMA_PCT",
            type="float",
            default=-2.0,
            min=-10.0,
            max=0.0,
            description="Distance from EMA percentage for buy trigger (negative = below EMA)",
        ),
        ParamDefinition(
            env_key="SWING_BUY_ATR_SPIKE_MIN",
            type="float",
            default=1.0,
            min=0.5,
            max=5.0,
            description="Minimum ATR spike multiplier for buy signal",
        ),
        ParamDefinition(
            env_key="SWING_BUY_ATR_SPIKE_MAX",
            type="float",
            default=5.0,
            min=1.0,
            max=10.0,
            description="Maximum ATR spike multiplier for buy signal",
        ),
        ParamDefinition(
            env_key="SWING_BUY_VOLUME_RECOVERY",
            type="float",
            default=1.0,
            min=0.5,
            max=5.0,
            description="Volume recovery multiplier required for buy",
        ),
        ParamDefinition(
            env_key="SWING_BUY_REQUIRE_REJECTION",
            type="bool",
            default=False,
            description="Require bullish rejection candle before buy",
        ),
        ParamDefinition(
            env_key="SWING_BUY_COOLDOWN_HOURS",
            type="int",
            default=4,
            min=1,
            max=48,
            description="Hours to wait between buy trades",
        ),
        ParamDefinition(
            env_key="SWING_BUY_MAX_TRANCHES",
            type="int",
            default=5,
            min=1,
            max=20,
            description="Maximum number of buy tranches per cycle",
        ),
        ParamDefinition(
            env_key="SWING_BUY_TRANCHE_PCT",
            type="float",
            default=0.50,
            min=0.05,
            max=1.0,
            description="Fraction of USDC to use per buy tranche",
        ),
        ParamDefinition(
            env_key="SWING_SELL_RSI_MIN",
            type="int",
            default=78,
            min=60,
            max=95,
            description="Minimum RSI threshold for sell signal (overbought level)",
        ),
        ParamDefinition(
            env_key="SWING_SELL_DIST_EMA_PCT",
            type="float",
            default=7.0,
            min=1.0,
            max=20.0,
            description="Distance above EMA percentage for sell trigger",
        ),
        ParamDefinition(
            env_key="SWING_SELL_VOLUME_SPIKE",
            type="float",
            default=1.2,
            min=0.5,
            max=5.0,
            description="Volume spike multiplier required for sell",
        ),
        ParamDefinition(
            env_key="SWING_SELL_COOLDOWN_HOURS",
            type="int",
            default=8,
            min=1,
            max=48,
            description="Hours to wait between sell trades",
        ),
        ParamDefinition(
            env_key="SWING_SELL_MAX_TRANCHES",
            type="int",
            default=6,
            min=1,
            max=20,
            description="Maximum number of sell tranches per cycle",
        ),
        ParamDefinition(
            env_key="SWING_SELL_TRANCHE_PCT",
            type="float",
            default=0.25,
            min=0.05,
            max=1.0,
            description="Fraction of ETH to sell per tranche",
        ),
        ParamDefinition(
            env_key="SWING_MAX_TRADES_PER_DAY",
            type="int",
            default=8,
            min=1,
            max=50,
            description="Maximum total trades (buy+sell) per day",
        ),
        ParamDefinition(
            env_key="SWING_BULL_BLOCK_SELL",
            type="bool",
            default=True,
            description="Block sell actions during strong bull trend",
        ),
        ParamDefinition(
            env_key="SWING_BULL_MIN_DIST_EMA200_PCT",
            type="float",
            default=5.0,
            min=1.0,
            max=20.0,
            description="Minimum distance above EMA200 to detect bull trend (%)",
        ),
        ParamDefinition(
            env_key="SWING_BTC_BLOCK_SELL_OVERBOUGHT",
            type="bool",
            default=True,
            description="Block ETH sell when BTC RSI is overbought",
        ),
        ParamDefinition(
            env_key="SWING_BTC_OVERBOUGHT_RSI",
            type="float",
            default=70.0,
            min=50.0,
            max=95.0,
            description="BTC RSI threshold for overbought detection",
        ),
        ParamDefinition(
            env_key="SWING_BTC_TIMEFRAME",
            type="str",
            default="4h",
            description="Timeframe for BTC RSI check (1h or 4h)",
        ),
        ParamDefinition(
            env_key="SWING_BUY_DISABLE_EMA_GATE",
            type="bool",
            default=True,
            description="Disable EMA50>EMA200 gate filter for buy signals",
        ),
        ParamDefinition(
            env_key="SWING_BEARISH_BUY_SIZE_MULT",
            type="float",
            default=1.0,
            min=0.1,
            max=1.0,
            description="Buy size multiplier during bearish 4H trend (1.0 = no throttle)",
        ),
        ParamDefinition(
            env_key="SWING_ENABLE_SHALLOW_BUY",
            type="bool",
            default=True,
            description="Enable shallow buy mode for smaller dips",
        ),
        ParamDefinition(
            env_key="SWING_SHALLOW_RSI_MAX",
            type="int",
            default=44,
            min=30,
            max=55,
            description="Maximum RSI for shallow buy trigger",
        ),
        ParamDefinition(
            env_key="SWING_SHALLOW_DIST_EMA_PCT",
            type="float",
            default=-0.8,
            min=-5.0,
            max=0.0,
            description="Distance from EMA for shallow buy (%)",
        ),
        ParamDefinition(
            env_key="SWING_SHALLOW_TRANCHE_PCT",
            type="float",
            default=0.18,
            min=0.05,
            max=0.5,
            description="Fraction of USDC per shallow buy tranche",
        ),
        ParamDefinition(
            env_key="SWING_SHALLOW_MAX_TRANCHES",
            type="int",
            default=6,
            min=1,
            max=20,
            description="Maximum shallow buy tranches per cycle",
        ),
        ParamDefinition(
            env_key="SWING_SHALLOW_COOLDOWN_HOURS",
            type="int",
            default=10,
            min=1,
            max=48,
            description="Hours between shallow buy trades",
        ),
    ],
    "rsi_divergence": [
        ParamDefinition(
            env_key="RSI_DIV_TRADING_MODE",
            type="str",
            default="paper",
            description="Trading mode: paper or live",
        ),
        ParamDefinition(
            env_key="RSI_DIV_PIVOT_BARS",
            type="int",
            default=5,
            min=2,
            max=20,
            description="Number of bars to look back for pivot detection",
        ),
        ParamDefinition(
            env_key="RSI_DIV_PIVOT_MIN_SEPARATION",
            type="int",
            default=30,
            min=5,
            max=100,
            description="Minimum bars between pivots",
        ),
        ParamDefinition(
            env_key="RSI_DIV_COOLDOWN_MINUTES",
            type="int",
            default=30,
            min=5,
            max=240,
            description="Cooldown minutes between divergence signals",
        ),
        ParamDefinition(
            env_key="RSI_DIV_VOLUME_FILTER_ENABLED",
            type="bool",
            default=True,
            description="Enable volume spike filter for divergence signals",
        ),
        ParamDefinition(
            env_key="RSI_DIV_VOLUME_SPIKE_MIN",
            type="float",
            default=1.5,
            min=1.0,
            max=5.0,
            description="Minimum volume spike multiplier for filter",
        ),
        ParamDefinition(
            env_key="RSI_DIV_RSI_EXTREME_FILTER_ENABLED",
            type="bool",
            default=True,
            description="Enable RSI extreme filter for divergence signals",
        ),
        ParamDefinition(
            env_key="RSI_DIV_RSI_EXTREME_BULLISH_MAX",
            type="int",
            default=30,
            min=15,
            max=45,
            description="Maximum RSI for bullish divergence extreme filter",
        ),
        ParamDefinition(
            env_key="RSI_DIV_RSI_EXTREME_BEARISH_MIN",
            type="int",
            default=70,
            min=55,
            max=90,
            description="Minimum RSI for bearish divergence extreme filter",
        ),
        ParamDefinition(
            env_key="RSI_DIV_PAPER_INITIAL_USDC",
            type="float",
            default=10000.0,
            min=100.0,
            max=1000000.0,
            description="Initial USDC balance for paper trading",
        ),
    ],
    "bottom_detector_multi": [
        ParamDefinition(
            env_key="MIN_VOLUME_USD_1H",
            type="float",
            default=30000.0,
            min=1000.0,
            max=10000000.0,
            description="Minimum 1H volume in USD for signal validity",
        ),
        ParamDefinition(
            env_key="RSI_BUY_THRESHOLD",
            type="float",
            default=40.0,
            min=10.0,
            max=50.0,
            description="RSI threshold below which buy signals are considered",
        ),
        ParamDefinition(
            env_key="PULLBACK_TOUCH_PCT",
            type="float",
            default=0.010,
            min=0.001,
            max=0.1,
            description="Pullback touch percentage for signal confirmation",
        ),
        ParamDefinition(
            env_key="VOLATILITY_MAX_RANGE_MULT",
            type="float",
            default=2.5,
            min=1.0,
            max=5.0,
            description="Maximum volatility range multiplier",
        ),
    ],
    "bottom_detector_macro": [
        ParamDefinition(
            env_key="MIN_VOLUME_USD_1H",
            type="float",
            default=30000.0,
            min=1000.0,
            max=10000000.0,
            description="Minimum 1H volume in USD for signal validity",
        ),
        ParamDefinition(
            env_key="RSI_BUY_THRESHOLD",
            type="float",
            default=40.0,
            min=10.0,
            max=50.0,
            description="RSI threshold below which buy signals are considered",
        ),
    ],
    "alerts": [
        ParamDefinition(
            env_key="TELEGRAM_CHAT_ID",
            type="str",
            default="",
            description="Telegram chat ID for alert notifications",
        ),
    ],
    "monitor_daemon": [
        ParamDefinition(
            env_key="DASHBOARD_REFRESH_SEC",
            type="int",
            default=2,
            min=1,
            max=60,
            description="Dashboard refresh interval in seconds",
        ),
    ],
}


class ConfigManager:
    """Manages bot configuration via .env file.

    Reads parameter values from .env, validates updates, and performs
    atomic writes (write to .env.tmp, validate, then os.replace to .env).
    Sensitive parameters are excluded from reads and rejected on writes.
    """

    def __init__(self, project_root: Path | None = None) -> None:
        self._project_root = project_root or PROJECT_ROOT
        self._env_path = self._project_root / ".env"

    def get_config(self, bot_id: str) -> list[ParamMeta]:
        """Read .env and return parameter metadata for the given bot.

        Args:
            bot_id: The bot identifier (must exist in BOT_PARAM_REGISTRY).

        Returns:
            List of ParamMeta objects with current values from .env.

        Raises:
            KeyError: If bot_id is not found in the registry.
        """
        if bot_id not in BOT_PARAM_REGISTRY:
            raise KeyError(f"Bot '{bot_id}' not found in parameter registry")

        env_values = self._read_env_file()
        param_defs = BOT_PARAM_REGISTRY[bot_id]
        result: list[ParamMeta] = []

        for param_def in param_defs:
            # Skip sensitive parameters
            if param_def.env_key in SENSITIVE_PARAMS:
                continue

            # Get current value from .env or use default
            raw_value = env_values.get(param_def.env_key)
            if raw_value is not None:
                value = self._parse_value(raw_value, param_def.type)
            else:
                value = param_def.default

            result.append(
                ParamMeta(
                    name=param_def.env_key,
                    type=param_def.type,
                    value=value,
                    default=param_def.default,
                    min=param_def.min,
                    max=param_def.max,
                    description=param_def.description,
                )
            )

        return result

    def update_config(
        self, bot_id: str, params: dict[str, Any]
    ) -> ConfigUpdateResult:
        """Validate and atomically write parameter updates to .env.

        Args:
            bot_id: The bot identifier.
            params: Dict of param_name -> new_value to update.

        Returns:
            ConfigUpdateResult with update details.

        Raises:
            KeyError: If bot_id is not found in the registry.
            PermissionError: If attempting to modify sensitive parameters (403).
            ValueError: If any parameter fails validation (422).
            OSError: If .env write fails (500).
        """
        if bot_id not in BOT_PARAM_REGISTRY:
            raise KeyError(f"Bot '{bot_id}' not found in parameter registry")

        # Check for sensitive params — reject with 403
        sensitive_attempted = set(params.keys()) & SENSITIVE_PARAMS
        if sensitive_attempted:
            raise PermissionError(
                f"Cannot modify sensitive parameters: {sorted(sensitive_attempted)}"
            )

        # Build lookup of valid param definitions for this bot
        param_defs = BOT_PARAM_REGISTRY[bot_id]
        param_def_map: dict[str, ParamDefinition] = {
            p.env_key: p for p in param_defs
        }

        # Validate ALL params before writing (atomicity: all or nothing)
        validation_errors: list[dict[str, Any]] = []
        validated_params: dict[str, str] = {}  # env_key -> string value for .env

        for param_name, new_value in params.items():
            if param_name not in param_def_map:
                validation_errors.append(
                    {
                        "name": param_name,
                        "value": new_value,
                        "reason": "unknown_parameter",
                        "allowed": [p.env_key for p in param_defs],
                    }
                )
                continue

            defn = param_def_map[param_name]
            error = self._validate_param(defn, new_value)
            if error:
                validation_errors.append(error)
            else:
                # Convert to string for .env file
                validated_params[param_name] = self._value_to_env_str(
                    new_value, defn.type
                )

        if validation_errors:
            raise ValueError(validation_errors)

        # Atomic write: read current .env, update values, write to .tmp, rename
        try:
            self._atomic_write_env(validated_params)
        except OSError as e:
            logger.error("Failed to write .env: %s", e)
            raise OSError(f"Failed to save configuration: {e}") from e

        # Notify bot to reload (placeholder with 10s timeout)
        reload_confirmed = self._notify_bot_reload(bot_id)

        warning = None
        if not reload_confirmed:
            warning = (
                f"Configuration saved but bot '{bot_id}' did not confirm "
                f"reload within 10 seconds. Restart the bot manually to "
                f"apply changes."
            )

        return ConfigUpdateResult(
            bot_id=bot_id,
            updated_params=list(validated_params.keys()),
            reload_confirmed=reload_confirmed,
            warning=warning,
        )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _read_env_file(self) -> dict[str, str]:
        """Read .env file and return key-value pairs.

        Handles comments, blank lines, and quoted values.
        """
        env_values: dict[str, str] = {}

        if not self._env_path.exists():
            logger.warning(".env file not found at %s", self._env_path)
            return env_values

        try:
            content = self._env_path.read_text(encoding="utf-8")
        except OSError as e:
            logger.error("Failed to read .env: %s", e)
            return env_values

        for line in content.splitlines():
            line = line.strip()
            # Skip empty lines and comments
            if not line or line.startswith("#"):
                continue
            # Parse KEY=VALUE
            if "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip()
            # Remove surrounding quotes if present
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
                value = value[1:-1]
            env_values[key] = value

        return env_values

    def _parse_value(
        self, raw: str, param_type: str
    ) -> str | int | float | bool:
        """Parse a raw string value from .env into the appropriate Python type."""
        try:
            if param_type == "int":
                return int(raw)
            elif param_type == "float":
                return float(raw)
            elif param_type == "bool":
                return raw.lower() in ("true", "1", "yes")
            else:
                return raw
        except (ValueError, TypeError):
            return raw

    def _validate_param(
        self, defn: ParamDefinition, value: Any
    ) -> dict[str, Any] | None:
        """Validate a parameter value against its definition.

        Returns None if valid, or an error dict if invalid.
        """
        # Type validation
        if defn.type == "int":
            if not isinstance(value, int) or isinstance(value, bool):
                return {
                    "name": defn.env_key,
                    "value": value,
                    "reason": "type_error",
                    "expected_type": "int",
                    "allowed_range": (
                        f"{defn.min}-{defn.max}"
                        if defn.min is not None
                        else None
                    ),
                }
            # Range validation
            if defn.min is not None and value < defn.min:
                return {
                    "name": defn.env_key,
                    "value": value,
                    "reason": "out_of_range",
                    "min": defn.min,
                    "max": defn.max,
                }
            if defn.max is not None and value > defn.max:
                return {
                    "name": defn.env_key,
                    "value": value,
                    "reason": "out_of_range",
                    "min": defn.min,
                    "max": defn.max,
                }

        elif defn.type == "float":
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                return {
                    "name": defn.env_key,
                    "value": value,
                    "reason": "type_error",
                    "expected_type": "float",
                    "allowed_range": (
                        f"{defn.min}-{defn.max}"
                        if defn.min is not None
                        else None
                    ),
                }
            # Range validation
            if defn.min is not None and value < defn.min:
                return {
                    "name": defn.env_key,
                    "value": value,
                    "reason": "out_of_range",
                    "min": defn.min,
                    "max": defn.max,
                }
            if defn.max is not None and value > defn.max:
                return {
                    "name": defn.env_key,
                    "value": value,
                    "reason": "out_of_range",
                    "min": defn.min,
                    "max": defn.max,
                }

        elif defn.type == "bool":
            if not isinstance(value, bool):
                return {
                    "name": defn.env_key,
                    "value": value,
                    "reason": "type_error",
                    "expected_type": "bool",
                }

        elif defn.type == "str":
            if not isinstance(value, str):
                return {
                    "name": defn.env_key,
                    "value": value,
                    "reason": "type_error",
                    "expected_type": "str",
                }

        return None

    def _value_to_env_str(self, value: Any, param_type: str) -> str:
        """Convert a validated value to its .env string representation."""
        if param_type == "bool":
            return "true" if value else "false"
        return str(value)

    def _atomic_write_env(self, updates: dict[str, str]) -> None:
        """Atomically update .env file with new values.

        Pattern: read current content, update values in-place, write to
        .env.tmp, validate the temp file, then os.replace() to .env.
        If any step fails, the original .env remains unchanged.
        """
        # Read current .env content preserving comments and structure
        if self._env_path.exists():
            original_content = self._env_path.read_text(encoding="utf-8")
        else:
            original_content = ""

        lines = original_content.splitlines(keepends=True)
        updated_keys: set[str] = set()
        new_lines: list[str] = []

        for line in lines:
            stripped = line.strip()
            # Preserve comments and blank lines
            if not stripped or stripped.startswith("#"):
                new_lines.append(line)
                continue

            if "=" not in stripped:
                new_lines.append(line)
                continue

            key, _, _ = stripped.partition("=")
            key = key.strip()

            if key in updates:
                # Replace the value, preserve the line ending
                ending = "\n" if line.endswith("\n") else ""
                new_lines.append(f"{key}={updates[key]}{ending}")
                updated_keys.add(key)
            else:
                new_lines.append(line)

        # Append any new keys that weren't in the original file
        for key, value in updates.items():
            if key not in updated_keys:
                new_lines.append(f"{key}={value}\n")

        new_content = "".join(new_lines)

        # Write to temporary file first
        tmp_path = self._env_path.with_suffix(".env.tmp")
        try:
            tmp_path.write_text(new_content, encoding="utf-8")
        except OSError as e:
            # Clean up temp file if partial write
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise OSError(f"Failed to write temporary file: {e}") from e

        # Validate: ensure temp file is readable and has content
        try:
            validation_content = tmp_path.read_text(encoding="utf-8")
            if not validation_content.strip():
                tmp_path.unlink(missing_ok=True)
                raise OSError("Temporary file is empty after write")
        except OSError as e:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise OSError(f"Validation of temporary file failed: {e}") from e

        # Atomic rename: replace .env with .env.tmp
        try:
            os.replace(str(tmp_path), str(self._env_path))
        except OSError as e:
            # Rollback: remove temp file, original .env is untouched
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise OSError(f"Failed to replace .env file: {e}") from e

    def _notify_bot_reload(self, bot_id: str, timeout: float = 10.0) -> bool:
        """Notify a bot to reload its configuration.

        This is a placeholder implementation. The actual reload mechanism
        depends on the bot implementation (e.g., signal, IPC, file watch).
        For now, returns False after timeout to indicate the bot did not
        confirm reload.

        Args:
            bot_id: The bot to notify.
            timeout: Maximum seconds to wait for confirmation.

        Returns:
            True if bot confirmed reload, False if timeout.
        """
        # Placeholder: actual implementation would send a signal or IPC message
        # to the bot process and wait for acknowledgment.
        # For now, we simply return False to indicate no confirmation received.
        logger.info(
            "Reload notification sent to bot '%s' (placeholder, timeout=%ss)",
            bot_id,
            timeout,
        )
        return False
