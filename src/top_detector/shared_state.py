"""Shared state file system for the Top Detector.

Writes/reads top detector state to a JSON file that other bots (grid, swing)
can consume to react to top detection warnings automatically.

The state file is written atomically (write to temp file, then rename) to
prevent corruption from concurrent reads during writes.

State file path is configurable via env var TOP_STATE_FILE with default
``data/top_detector_state.json``.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

# Default state file path (relative to project root)
_DEFAULT_STATE_FILE = "data/top_detector_state.json"


def _state_file_path() -> Path:
    """Return the configured state file path."""
    return Path(os.environ.get("TOP_STATE_FILE", _DEFAULT_STATE_FILE))


def write_top_state(assets_data: dict[str, dict]) -> None:
    """Atomically write top detector state to the shared JSON file.

    Writes to a temporary file first, then renames to the target path
    to prevent corruption from concurrent reads.

    Parameters
    ----------
    assets_data : dict[str, dict]
        Mapping of asset symbol to state dict. Each value should contain:
        - score (float): confluence score
        - tier (str): alert tier ("none", "caution", "warning", "critical")
        - grid_action (str): recommended grid bot action
        - swing_action (str): recommended swing bot action
        - is_alert_active (bool): whether alert is currently active
        - updated_at (str): ISO timestamp of this asset's evaluation
    """
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")

    state = {
        "last_updated": now_iso,
        "assets": assets_data,
    }

    file_path = _state_file_path()

    try:
        # Ensure parent directory exists
        file_path.parent.mkdir(parents=True, exist_ok=True)

        # Atomic write: write to temp file in same directory, then rename
        fd, tmp_path = tempfile.mkstemp(
            dir=str(file_path.parent),
            prefix=".top_state_",
            suffix=".tmp",
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2)

            # Atomic rename (on same filesystem)
            os.replace(tmp_path, str(file_path))
        except Exception:
            # Clean up temp file on failure
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

        logger.debug("Top detector shared state written to %s", file_path)

    except Exception as e:
        logger.warning("Failed to write top detector shared state: %s", e)


def read_top_state() -> dict | None:
    """Read the top detector shared state file.

    Returns
    -------
    dict | None
        Parsed state dict, or None if file is missing or corrupt.
    """
    file_path = _state_file_path()

    try:
        if not file_path.exists():
            return None

        with open(file_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        # Basic validation
        if not isinstance(data, dict) or "assets" not in data:
            logger.warning("Top detector state file has invalid structure")
            return None

        return data

    except (json.JSONDecodeError, OSError) as e:
        logger.warning("Failed to read top detector shared state: %s", e)
        return None


def get_asset_tier(symbol: str) -> str:
    """Return the alert tier for a specific asset.

    Parameters
    ----------
    symbol : str
        Asset ticker (e.g., "ETH", "BTC").

    Returns
    -------
    str
        Tier string ("none", "caution", "warning", "critical").
        Returns "none" if asset not found or state unavailable.
    """
    try:
        state = read_top_state()
        if state is None:
            return "none"
        asset_data = state.get("assets", {}).get(symbol.upper(), {})
        return asset_data.get("tier", "none")
    except Exception:
        return "none"


def get_grid_action(symbol: str) -> str:
    """Return the recommended grid bot action for an asset.

    Parameters
    ----------
    symbol : str
        Asset ticker (e.g., "ETH", "BTC").

    Returns
    -------
    str
        Action string ("normal", "shrink", "pause", "stop").
        Returns "normal" if asset not found or state unavailable.
    """
    try:
        state = read_top_state()
        if state is None:
            return "normal"
        asset_data = state.get("assets", {}).get(symbol.upper(), {})
        return asset_data.get("grid_action", "normal")
    except Exception:
        return "normal"


def get_swing_action(symbol: str) -> str:
    """Return the recommended swing bot action for an asset.

    Parameters
    ----------
    symbol : str
        Asset ticker (e.g., "ETH", "BTC").

    Returns
    -------
    str
        Action string ("normal", "no_new_longs", "take_profit", "close_all").
        Returns "normal" if asset not found or state unavailable.
    """
    try:
        state = read_top_state()
        if state is None:
            return "normal"
        asset_data = state.get("assets", {}).get(symbol.upper(), {})
        return asset_data.get("swing_action", "normal")
    except Exception:
        return "normal"


def is_state_stale(max_age_minutes: int = 30) -> bool:
    """Check if the state file is older than max_age_minutes.

    Parameters
    ----------
    max_age_minutes : int
        Maximum acceptable age in minutes. Default 30.

    Returns
    -------
    bool
        True if state is stale (older than max_age_minutes) or missing.
        False if state is fresh.
    """
    try:
        state = read_top_state()
        if state is None:
            return True

        last_updated = state.get("last_updated")
        if not last_updated:
            return True

        # Parse ISO timestamp
        updated_dt = datetime.fromisoformat(last_updated)
        now_dt = datetime.now(timezone.utc)

        age_minutes = (now_dt - updated_dt).total_seconds() / 60.0
        return age_minutes > max_age_minutes

    except Exception:
        return True


# TODO: Wire grid bot integration (src/grid_cli.py) to read get_grid_action()
# and react to "shrink", "pause", "stop" actions. The grid bot's tick/loop
# should call get_grid_action("ETH") before placing new orders.
