"""Persistent state for the Multi-Signal Bottom Detector.

Format JSON (version 1):

    {
      "version": 1,
      "last_eval_timestamp": 1700000000,
      "confluence_score": 0.72,
      "signal_active": {
        "volume": true,
        "mtf_rsi": true,
        "funding_rate": false,
        "exchange_flow": true
      },
      "is_buy_active": true,
      "last_buy_recommendation_ts": 1700000000,
      "last_notification_ts": 1700000000,
      "updated_at": "2024-01-15T08:00:00Z"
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

from src.bottom_detector.models import DetectorState

logger = logging.getLogger(__name__)

STATE_VERSION = 1
STATE_FILE_PATH = Path("logs/bottom_detector_state.json")


def _to_dict(state: DetectorState) -> dict:
    """Serialize DetectorState to a JSON-compatible dict with version field."""
    return {
        "version": STATE_VERSION,
        "last_eval_timestamp": state.last_eval_timestamp,
        "confluence_score": state.confluence_score,
        "signal_active": dict(state.signal_active),
        "is_buy_active": state.is_buy_active,
        "last_buy_recommendation_ts": state.last_buy_recommendation_ts,
        "last_notification_ts": state.last_notification_ts,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def _from_dict(d: dict) -> DetectorState:
    """Deserialize a dict into a DetectorState, with safe defaults for missing fields."""
    return DetectorState(
        last_eval_timestamp=d.get("last_eval_timestamp"),
        confluence_score=float(d.get("confluence_score", 0.0)),
        signal_active=dict(d.get("signal_active") or {}),
        is_buy_active=bool(d.get("is_buy_active", False)),
        last_buy_recommendation_ts=d.get("last_buy_recommendation_ts"),
        last_notification_ts=d.get("last_notification_ts"),
    )


def load_state(path: Path = STATE_FILE_PATH) -> Optional[DetectorState]:
    """Load detector state from JSON file.

    Returns None if the file is missing, contains invalid JSON, or has
    an incompatible version — the caller should start with fresh state.
    """
    if not path.exists():
        return None
    try:
        with path.open("r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        logger.warning(
            "State file %s could not be read (%s) — will start fresh.", path, e
        )
        return None

    if not isinstance(d, dict):
        logger.warning("State file %s is not a JSON object — will start fresh.", path)
        return None

    if d.get("version") != STATE_VERSION:
        logger.warning(
            "State file version mismatch (got %r, expected %r). Starting fresh.",
            d.get("version"),
            STATE_VERSION,
        )
        return None

    try:
        return _from_dict(d)
    except (TypeError, ValueError, KeyError) as e:
        logger.warning(
            "State file %s has invalid data (%s) — will start fresh.", path, e
        )
        return None


def save_state(state: DetectorState, path: Path = STATE_FILE_PATH) -> None:
    """Persist detector state to JSON file atomically.

    Uses temp-file + os.replace pattern so a crash mid-write never
    corrupts the state file. On filesystem errors, logs the error and
    returns without raising — the state is retained in memory and will
    be retried on the next evaluation cycle.
    """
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
