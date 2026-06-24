"""Persistent per-asset state for the Macro Bottom Detector.

Format JSON (version 1):

    {
      "version": 1,
      "last_eval_ts": 1700000000,
      "score": 0.72,
      "signal_available": {
        "ma200_distance": true,
        "weekly_rsi": true,
        "volatility_compression": true,
        "funding_trend": false,
        "ath_drawdown": true
      },
      "signal_strengths": {
        "ma200_distance": 0.65,
        "weekly_rsi": 0.80,
        "volatility_compression": 0.40,
        "funding_trend": 0.0,
        "ath_drawdown": 0.55
      },
      "last_alert_ts": 1699000000,
      "is_macro_bottom": true,
      "updated_at": "2024-01-15T00:00:00Z"
    }

Atomic-write: write to temp file then ``os.replace`` so a crash mid-save
never corrupts the state file.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from src.macro_bottom_detector.models import MacroState

logger = logging.getLogger(__name__)

STATE_VERSION = 1


def state_path_for_symbol(symbol: str) -> Path:
    """Compute state file path for a given asset symbol.

    Returns
    -------
    Path
        Path to ``logs/macro_bottom_state_{symbol_lower}.json``.
    """
    return Path(f"logs/macro_bottom_state_{symbol.lower()}.json")


def _state_to_dict(state: MacroState) -> dict:
    """Serialize MacroState to a JSON-compatible dict with version field."""
    return {
        "version": STATE_VERSION,
        "last_eval_ts": state.last_eval_ts,
        "score": state.score,
        "signal_available": dict(state.signal_available),
        "signal_strengths": dict(state.signal_strengths),
        "last_alert_ts": state.last_alert_ts,
        "is_macro_bottom": state.is_macro_bottom,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def _dict_to_state(d: dict) -> MacroState:
    """Deserialize a dict into a MacroState, with safe defaults for missing fields."""
    return MacroState(
        last_eval_ts=d.get("last_eval_ts"),
        score=float(d.get("score", 0.0)),
        signal_available=dict(d.get("signal_available") or {}),
        signal_strengths=dict(d.get("signal_strengths") or {}),
        last_alert_ts=d.get("last_alert_ts"),
        is_macro_bottom=bool(d.get("is_macro_bottom", False)),
    )


def save_macro_state(state: MacroState, symbol: str) -> None:
    """Persist macro state atomically using temp-file-then-replace.

    Uses temp-file + os.replace pattern so a crash mid-write never
    corrupts the state file.

    Parameters
    ----------
    state : MacroState
        The state to persist.
    symbol : str
        Asset symbol used to determine the file path.
    """
    path = state_path_for_symbol(symbol)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(
        prefix=path.name + ".", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(_state_to_dict(state), f, indent=2)
        os.replace(tmp_path, path)
    except Exception:
        # Clean up temp file on failure
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def load_macro_state(symbol: str) -> Optional[MacroState]:
    """Load macro state from JSON file.

    Returns None if the file is missing, contains invalid JSON, or has
    an incompatible version — the caller should start with fresh state.

    Parameters
    ----------
    symbol : str
        Asset symbol used to determine the file path.

    Returns
    -------
    MacroState or None
        The loaded state, or None if the file cannot be read or is invalid.
    """
    path = state_path_for_symbol(symbol)
    if not path.exists():
        return None
    try:
        with path.open("r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        logger.warning(
            "Macro state file %s could not be read (%s) — will start fresh.",
            path,
            e,
        )
        return None

    if not isinstance(d, dict):
        logger.warning(
            "Macro state file %s is not a JSON object — will start fresh.", path
        )
        return None

    if d.get("version") != STATE_VERSION:
        logger.warning(
            "Macro state file version mismatch (got %r, expected %r). Starting fresh.",
            d.get("version"),
            STATE_VERSION,
        )
        return None

    try:
        return _dict_to_state(d)
    except (TypeError, ValueError, KeyError) as e:
        logger.warning(
            "Macro state file %s has invalid data (%s) — will start fresh.",
            path,
            e,
        )
        return None
