"""CSV logging for events and trades."""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from src.models import Position


class CsvEventLogger:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            with self.path.open("w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["ts_utc", "level", "event", "detail"])

    def log(self, level: str, event: str, detail: str = "") -> None:
        ts = datetime.now(timezone.utc).isoformat()
        with self.path.open("a", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow([ts, level, event, detail])


class CsvTradeLogger:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            with self.path.open("w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(
                    [
                        "ts_utc",
                        "action",
                        "position_id",
                        "side",
                        "price",
                        "size_eth",
                        "pnl_usd",
                        "reason",
                        "extra",
                    ]
                )

    def trade(
        self,
        action: str,
        position: Position | None,
        price: float,
        pnl_usd: float = 0.0,
        reason: str = "",
        extra: Mapping[str, Any] | None = None,
    ) -> None:
        ts = datetime.now(timezone.utc).isoformat()
        pid = position.id if position else ""
        side = position.side.value if position else ""
        sz = position.size_eth if position else 0.0
        ex = ""
        if extra:
            ex = ";".join(f"{k}={v}" for k, v in extra.items())
        with self.path.open("a", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow([ts, action, pid, side, price, sz, pnl_usd, reason, ex])
