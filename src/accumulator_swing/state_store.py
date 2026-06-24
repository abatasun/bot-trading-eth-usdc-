"""Persistent state untuk swing-accumulator runner.

Format JSON (versi 1):

    {
      "version": 1,
      "policy_state": {
        "last_sell_ts": 1700000000,
        "last_buy_ts": null,
        "sell_tranches_used": 0,
        "buy_tranches_used": 0,
        "last_rsi": null,
        "equity_peak_usd": 6300.0,
        "emergency_stopped": false,
        "emergency_reason": "",
        "trade_count_by_day": {"2026-05-15": 1}
      },
      "paper_portfolio": {              # hanya saat mode=paper
        "eth": 0.0,
        "usdc": 6300.0,
        "start_eth": 0.0,
        "start_usdc": 6300.0
      },
      "mode": "paper",
      "updated_at": "2026-05-15T10:00:00Z"
    }

Atomic-write: tulis ke ``.tmp`` lalu ``os.replace`` agar restart tidak
korup di tengah save.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from src.accumulator_swing.policy import SwingPolicyState

logger = logging.getLogger(__name__)

STATE_VERSION = 1


@dataclass
class SwingPaperPortfolio:
    eth: float = 0.0
    usdc: float = 0.0
    start_eth: float = 0.0
    start_usdc: float = 0.0

    def equity_usd(self, mark_price: float) -> float:
        return self.eth * mark_price + self.usdc

    def initial_value_usd(self, mark_price: float) -> float:
        return self.start_eth * mark_price + self.start_usdc


@dataclass
class StoredSwingState:
    policy_state: SwingPolicyState = field(default_factory=SwingPolicyState)
    paper_portfolio: Optional[SwingPaperPortfolio] = None
    mode: str = "paper"
    updated_at: str = ""


def _to_dict(s: StoredSwingState) -> dict:
    return {
        "version": STATE_VERSION,
        "policy_state": asdict(s.policy_state),
        "paper_portfolio": asdict(s.paper_portfolio) if s.paper_portfolio else None,
        "mode": s.mode,
        "updated_at": s.updated_at,
    }


def _from_dict(d: dict) -> StoredSwingState:
    ps = d.get("policy_state") or {}
    pp_raw = d.get("paper_portfolio")
    state = SwingPolicyState(
        last_sell_ts=ps.get("last_sell_ts"),
        last_buy_ts=ps.get("last_buy_ts"),
        last_shallow_buy_ts=ps.get("last_shallow_buy_ts"),
        sell_tranches_used=int(ps.get("sell_tranches_used", 0)),
        buy_tranches_used=int(ps.get("buy_tranches_used", 0)),
        shallow_tranches_used=int(ps.get("shallow_tranches_used", 0)),
        last_rsi=ps.get("last_rsi"),
        equity_peak_usd=float(ps.get("equity_peak_usd", 0.0)),
        emergency_stopped=bool(ps.get("emergency_stopped", False)),
        emergency_reason=ps.get("emergency_reason", "") or "",
        trade_count_by_day=dict(ps.get("trade_count_by_day") or {}),
    )
    return StoredSwingState(
        policy_state=state,
        paper_portfolio=SwingPaperPortfolio(**pp_raw) if pp_raw else None,
        mode=d.get("mode", "paper"),
        updated_at=d.get("updated_at", ""),
    )


def load_state(path: Path) -> Optional[StoredSwingState]:
    if not path.exists():
        return None
    try:
        with path.open("r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        logger.warning("State file %s tidak bisa dibaca (%s) — akan dibuat baru.", path, e)
        return None
    if not isinstance(d, dict) or d.get("version") != STATE_VERSION:
        logger.warning("State file versi tidak cocok (got %r). Mulai baru.", d.get("version"))
        return None
    return _from_dict(d)


def save_state(path: Path, state: StoredSwingState) -> None:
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
