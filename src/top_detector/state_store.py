"""Persistent state for the Altcoin Top Detector.

Format JSON (version 1):

    {
      "version": 1,
      "last_eval_timestamp": 1700000000,
      "confluence_score": 0.82,
      "signal_active": {
        "rsi_overbought": true,
        "ema_overextension": true,
        "funding_rate": true,
        "bearish_divergence": false,
        "bollinger_band": true
      },
      "is_alert_active": true,
      "last_notification_ts": 1700000000,
      "updated_at": "2024-01-15T08:00:00Z"
    }

Each asset has its own state file at ``logs/top_detector_state_{symbol_lower}.json``.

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

from src.top_detector.models import TopDetectorState

logger = logging.getLogger(__name__)

STATE_VERSION = 1
STATE_DIR = Path("logs")


def _state_file_path(symbol: str) -> Path:
    """Return the state file path for a given asset symbol."""
    return STATE_DIR / f"top_detector_state_{symbol.lower()}.json"


def _to_dict(state: TopDetectorState) -> dict:
    """Serialize TopDetectorState to a JSON-compatible dict with version field."""
    return {
        "version": STATE_VERSION,
        "last_eval_timestamp": state.last_eval_timestamp,
        "confluence_score": state.confluence_score,
        "signal_active": dict(state.signal_active),
        "is_alert_active": state.is_alert_active,
        "last_notification_ts": state.last_notification_ts,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def _from_dict(d: dict) -> TopDetectorState:
    """Deserialize a dict into a TopDetectorState, with safe defaults for missing fields."""
    return TopDetectorState(
        version=d.get("version", STATE_VERSION),
        last_eval_timestamp=d.get("last_eval_timestamp"),
        confluence_score=float(d.get("confluence_score", 0.0)),
        signal_active=dict(d.get("signal_active") or {}),
        is_alert_active=bool(d.get("is_alert_active", False)),
        last_notification_ts=d.get("last_notification_ts"),
        updated_at=d.get("updated_at", ""),
    )


def load_state(symbol: str) -> TopDetectorState:
    """Load detector state from JSON file for a given asset symbol.

    Returns a fresh TopDetectorState if the file is missing, contains invalid
    JSON, or has an incompatible version.
    """
    path = _state_file_path(symbol)

    if not path.exists():
        logger.info(
            "State file %s not found — starting with fresh state for %s.",
            path,
            symbol.upper(),
        )
        return TopDetectorState()

    try:
        with path.open("r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        logger.info(
            "State file %s could not be read (%s) — starting with fresh state for %s.",
            path,
            e,
            symbol.upper(),
        )
        return TopDetectorState()

    if not isinstance(d, dict):
        logger.info(
            "State file %s is not a JSON object — starting with fresh state for %s.",
            path,
            symbol.upper(),
        )
        return TopDetectorState()

    if d.get("version") != STATE_VERSION:
        logger.info(
            "State file version mismatch (got %r, expected %r) for %s. Starting fresh.",
            d.get("version"),
            STATE_VERSION,
            symbol.upper(),
        )
        return TopDetectorState()

    try:
        return _from_dict(d)
    except (TypeError, ValueError, KeyError) as e:
        logger.info(
            "State file %s has invalid data (%s) — starting with fresh state for %s.",
            path,
            e,
            symbol.upper(),
        )
        return TopDetectorState()


def save_state(state: TopDetectorState, symbol: str) -> None:
    """Persist detector state to JSON file atomically for a given asset symbol.

    Uses temp-file + os.replace pattern so a crash mid-write never
    corrupts the state file. On filesystem errors, logs the error and
    returns without raising — the state is retained in memory and will
    be retried on the next evaluation cycle.
    """
    path = _state_file_path(symbol)
    path.parent.mkdir(parents=True, exist_ok=True)

    try:
        fd, tmp_path = tempfile.mkstemp(
            prefix=path.name + ".", dir=str(path.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(_to_dict(state), f, indent=2)
            os.replace(tmp_path, path)
        except Exception:
            # Clean up temp file on failure
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
    except OSError as e:
        logger.warning(
            "Failed to write state file %s (%s) — retaining in memory, will retry next cycle.",
            path,
            e,
        )
