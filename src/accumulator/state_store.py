"""Persistent state untuk accumulator.

State disimpan ke JSON sederhana. Dipakai paper & live agar bot bisa
di-restart tanpa kehilangan jadwal weekly DCA, cooldown dip, dan
saldo paper portfolio.

Format file (JSON):

    {
      "version": 1,
      "policy_state": {
        "last_weekly_buy_ts": 1700000000,
        "last_dip_24h_buy_ts": null,
        "last_dd_buy_ts": null
      },
      "paper_portfolio": {                # hanya saat mode=paper
        "eth": 0.0,
        "usdc": 6300.0,
        "start_usdc": 6300.0
      },
      "mode": "paper",
      "updated_at": "2026-05-15T10:00:00Z"
    }

Atomic write: write ke file ``.tmp`` dulu lalu rename, agar tidak
korup kalau proses dibunuh di tengah save.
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

from src.accumulator.policy import AccumulatorState

logger = logging.getLogger(__name__)

STATE_VERSION = 1


@dataclass
class PaperPortfolio:
    eth: float = 0.0
    usdc: float = 0.0
    start_usdc: float = 0.0

    def equity_usd(self, mark_price: float) -> float:
        return self.eth * mark_price + self.usdc


@dataclass
class StoredState:
    policy_state: AccumulatorState = field(default_factory=AccumulatorState)
    paper_portfolio: Optional[PaperPortfolio] = None
    mode: str = "paper"
    updated_at: str = ""


def _to_dict(s: StoredState) -> dict:
    return {
        "version": STATE_VERSION,
        "policy_state": asdict(s.policy_state),
        "paper_portfolio": asdict(s.paper_portfolio) if s.paper_portfolio else None,
        "mode": s.mode,
        "updated_at": s.updated_at,
    }


def _from_dict(d: dict) -> StoredState:
    ps = d.get("policy_state") or {}
    pp_raw = d.get("paper_portfolio")
    return StoredState(
        policy_state=AccumulatorState(
            last_weekly_buy_ts=ps.get("last_weekly_buy_ts"),
            last_dip_24h_buy_ts=ps.get("last_dip_24h_buy_ts"),
            last_dd_buy_ts=ps.get("last_dd_buy_ts"),
        ),
        paper_portfolio=PaperPortfolio(**pp_raw) if pp_raw else None,
        mode=d.get("mode", "paper"),
        updated_at=d.get("updated_at", ""),
    )


def load_state(path: Path) -> Optional[StoredState]:
    """Baca state dari file. Return None kalau tidak ada / korup."""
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


def save_state(path: Path, state: StoredState) -> None:
    """Tulis state secara atomic (tmp file + rename)."""
    state.updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    path.parent.mkdir(parents=True, exist_ok=True)

    fd, tmp_path = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(_to_dict(state), f, indent=2)
        # Atomic on POSIX; on Windows, replace untuk override aman.
        os.replace(tmp_path, path)
    except Exception:
        # Jangan tinggalkan tmp yang setengah jadi.
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
