"""Shared state file system for the Bottom Detector.

Writes/reads bottom detector state to a JSON file that other bots (grid, swing)
can consume to react to bottom detection signals automatically.

The state file is written atomically (write to temp file, then rename) to
prevent corruption from concurrent reads during writes.

State file path is configurable via env var BOTTOM_STATE_FILE with default
``data/bottom_detector_state.json``.

Tiered thresholds (based on backtest):
- score >= 0.45 → "strong_bottom" (100% accuracy)
- score >= 0.40 → "opportunity" (72.7% accuracy)
- score >= 0.35 → "watch" (61.9% accuracy)
- score < 0.35 → "none"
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
_DEFAULT_STATE_FILE = "data/bottom_detector_state.json"

# Tiered thresholds
_TIER_STRONG_BOTTOM = 0.45
_TIER_OPPORTUNITY = 0.40
_TIER_WATCH = 0.35


def _state_file_path() -> Path:
    """Return the configured state file path."""
    return Path(os.environ.get("BOTTOM_STATE_FILE", _DEFAULT_STATE_FILE))


def _classify_score(score: float) -> dict:
    """Classify a bottom detector score into tier and actions.

    Parameters
    ----------
    score : float
        Confluence score from the bottom detector.

    Returns
    -------
    dict
        Contains tier, grid_action, swing_action.
    """
    if score >= _TIER_STRONG_BOTTOM:
        return {
            "tier": "strong_bottom",
            "grid_action": "activate",
            "swing_action": "aggressive_buy",
        }
    elif score >= _TIER_OPPORTUNITY:
        return {
            "tier": "opportunity",
            "grid_action": "expand",
            "swing_action": "increase_buy_size",
        }
    elif score >= _TIER_WATCH:
        return {
            "tier": "watch",
            "grid_action": "normal",
            "swing_action": "allow_buy",
        }
    else:
        return {
            "tier": "none",
            "grid_action": "normal",
            "swing_action": "normal",
        }


def write_bottom_state(assets_data: dict[str, dict]) -> None:
    """Atomically write bottom detector state to the shared JSON file.

    Each asset dict in assets_data should contain at minimum a 'score' key.
    The tier, grid_action, and swing_action will be computed from the score
    if not already present.

    Parameters
    ----------
    assets_data : dict[str, dict]
        Mapping of asset symbol to state dict. Each value should contain:
        - score (float): confluence score
        - tier (str): alert tier (auto-computed if missing)
        - grid_action (str): recommended grid bot action (auto-computed)
        - swing_action (str): recommended swing bot action (auto-computed)
        - is_alert_active (bool): whether bottom alert is currently active
        - updated_at (str): ISO timestamp of this asset's evaluation
    """
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # Enrich each asset with tier/actions if not already present
    enriched_assets: dict[str, dict] = {}
    for symbol, data in assets_data.items():
        asset = dict(data)
        score = asset.get("score", 0.0)

        # Auto-classify if tier not provided
        if "tier" not in asset:
            classification = _classify_score(score)
            asset.update(classification)

        # Ensure updated_at
        if "updated_at" not in asset:
            asset["updated_at"] = now_iso

        enriched_assets[symbol.upper()] = asset

    state = {
        "last_updated": now_iso,
        "assets": enriched_assets,
    }

    file_path = _state_file_path()

    try:
        # Ensure parent directory exists
        file_path.parent.mkdir(parents=True, exist_ok=True)

        # Atomic write: write to temp file in same directory, then rename
        fd, tmp_path = tempfile.mkstemp(
            dir=str(file_path.parent),
            prefix=".bottom_state_",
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

        logger.debug("Bottom detector shared state written to %s", file_path)

    except Exception as e:
        logger.warning("Failed to write bottom detector shared state: %s", e)


def read_bottom_state() -> dict | None:
    """Read the bottom detector shared state file.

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
            logger.warning("Bottom detector state file has invalid structure")
            return None

        return data

    except (json.JSONDecodeError, OSError) as e:
        logger.warning("Failed to read bottom detector shared state: %s", e)
        return None


def get_asset_tier(symbol: str) -> str:
    """Return the bottom tier for a specific asset.

    Parameters
    ----------
    symbol : str
        Asset ticker (e.g., "ETH", "BTC").

    Returns
    -------
    str
        Tier string ("none", "watch", "opportunity", "strong_bottom").
        Returns "none" if asset not found or state unavailable.
    """
    try:
        state = read_bottom_state()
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
        Action string ("normal", "expand", "activate").
        Returns "normal" if asset not found or state unavailable.
    """
    try:
        state = read_bottom_state()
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
        Action string ("normal", "allow_buy", "increase_buy_size", "aggressive_buy").
        Returns "normal" if asset not found or state unavailable.
    """
    try:
        state = read_bottom_state()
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
        state = read_bottom_state()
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
