"""Persistent state for RSI divergence bot runner.

Format JSON (version 1):

    {
      "version": 1,
      "position": "eth" | "usdc",
      "last_signal_ts": 1700000000 | null,
      "last_signal_pivots": [ts1, ts2, ts3, ts4] | null,
      "last_trade_action": "buy" | "sell" | null,
      "last_trade_price": 2450.50 | null,
      "last_trade_amount": 2.5 | null,
      "last_swap_ts": 1700000000 | null,
      "updated_at": "2026-01-15T10:05:05Z"
    }

Atomic-write: write to temp file then ``os.replace`` so a crash mid-save
does not corrupt the state file.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger(__name__)

STATE_VERSION = 1

# Gap threshold in seconds (10 minutes = 600 seconds)
_GAP_THRESHOLD_SECONDS = 600


@dataclass
class RsiDivState:
    """Runtime state for the RSI divergence bot."""

    position: str = "usdc"  # "eth" or "usdc"
    last_signal_ts: Optional[int] = None  # UTC epoch seconds
    last_signal_pivots: Optional[List[int]] = None  # 4 timestamps for dedup
    last_trade_action: Optional[str] = None  # "buy" or "sell"
    last_trade_price: Optional[float] = None
    last_trade_amount: Optional[float] = None
    last_swap_ts: Optional[int] = None  # for cooldown tracking
    updated_at: str = ""


def _to_dict(state: RsiDivState) -> dict:
    """Serialize state to a JSON-compatible dict with version tag."""
    return {
        "version": STATE_VERSION,
        "position": state.position,
        "last_signal_ts": state.last_signal_ts,
        "last_signal_pivots": state.last_signal_pivots,
        "last_trade_action": state.last_trade_action,
        "last_trade_price": state.last_trade_price,
        "last_trade_amount": state.last_trade_amount,
        "last_swap_ts": state.last_swap_ts,
        "updated_at": state.updated_at,
    }


def _from_dict(d: dict) -> RsiDivState:
    """Deserialize a dict into an RsiDivState, with safe defaults."""
    pivots_raw = d.get("last_signal_pivots")
    pivots: Optional[List[int]] = None
    if isinstance(pivots_raw, list) and len(pivots_raw) == 4:
        pivots = [int(x) for x in pivots_raw]

    return RsiDivState(
        position=d.get("position", "usdc"),
        last_signal_ts=d.get("last_signal_ts"),
        last_signal_pivots=pivots,
        last_trade_action=d.get("last_trade_action"),
        last_trade_price=d.get("last_trade_price"),
        last_trade_amount=d.get("last_trade_amount"),
        last_swap_ts=d.get("last_swap_ts"),
        updated_at=d.get("updated_at", ""),
    )


def _check_gap(updated_at: str) -> None:
    """Log a warning if the state file's updated_at is more than 10 minutes ago."""
    if not updated_at:
        return
    try:
        last_update = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
        now = datetime.now(timezone.utc)
        gap_seconds = (now - last_update).total_seconds()
        if gap_seconds > _GAP_THRESHOLD_SECONDS:
            gap_minutes = gap_seconds / 60
            logger.warning(
                "State file gap detected: %.1f minutes since last update (%s).",
                gap_minutes,
                updated_at,
            )
    except (ValueError, TypeError) as e:
        logger.warning("Could not parse updated_at timestamp %r: %s", updated_at, e)


def load_state(path: Path) -> Optional[RsiDivState]:
    """Load persisted state from JSON file.

    Returns None if the file is missing, corrupt, or has a version mismatch.
    The caller should infer position from wallet balances in that case.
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

    if not isinstance(d, dict) or d.get("version") != STATE_VERSION:
        logger.warning(
            "State file version mismatch (got %r, expected %d). Starting fresh.",
            d.get("version") if isinstance(d, dict) else None,
            STATE_VERSION,
        )
        return None

    state = _from_dict(d)

    # Check for gap > 10 minutes since last update
    _check_gap(state.updated_at)

    return state


def save_state(path: Path, state: RsiDivState) -> None:
    """Persist state to JSON file atomically.

    Writes to a temporary file in the same directory, then uses os.replace()
    for an atomic rename. This ensures a crash mid-write never corrupts the
    state file.
    """
    state.updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    path.parent.mkdir(parents=True, exist_ok=True)

    fd, tmp_path = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(_to_dict(state), f, indent=2)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
