"""Backup harian swing_state.json + accumulator_state.json + log CSV penting.

Output: logs/state_backups/<YYYY-MM-DD>/...
Retention: hapus folder yg lebih lama dari --keep hari (default 30).

Pakai:
    python _state_backup.py            # backup sekali
    python _state_backup.py --keep 14  # backup + retention 14 hari
"""
from __future__ import annotations

import argparse
import shutil
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).parent
LOGS = ROOT / "logs"
BACKUPS = LOGS / "state_backups"

# File yang dibackup
TARGETS = [
    LOGS / "swing_state.json",
    LOGS / "accumulator_state.json",
    LOGS / "swing_paper.csv",
    LOGS / "accumulator_paper.csv",
    LOGS / "trades_history.csv",
    LOGS / "events.csv",
]


def backup_today() -> Path:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    dest = BACKUPS / today
    dest.mkdir(parents=True, exist_ok=True)
    copied = 0
    for src in TARGETS:
        if not src.exists():
            continue
        try:
            shutil.copy2(src, dest / src.name)
            copied += 1
        except Exception as e:
            print(f"[backup] gagal {src.name}: {e}")
    print(f"[backup] {copied} file -> {dest}")
    return dest


def cleanup(keep_days: int) -> None:
    if not BACKUPS.exists():
        return
    cutoff = (datetime.now(timezone.utc) - timedelta(days=keep_days)).date()
    removed = 0
    for d in BACKUPS.iterdir():
        if not d.is_dir():
            continue
        try:
            day = datetime.strptime(d.name, "%Y-%m-%d").date()
        except ValueError:
            continue
        if day < cutoff:
            try:
                shutil.rmtree(d)
                removed += 1
                print(f"[cleanup] hapus {d.name} (>{keep_days} hari)")
            except Exception as e:
                print(f"[cleanup] gagal hapus {d}: {e}")
    if removed == 0:
        print(f"[cleanup] tidak ada folder >{keep_days} hari yang perlu dihapus")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--keep", type=int, default=30, help="Hari retention (default 30)")
    args = p.parse_args()
    backup_today()
    cleanup(args.keep)


if __name__ == "__main__":
    main()
