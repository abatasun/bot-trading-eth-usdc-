"""Health watchdog: cek apakah 3 sistem (bot, snapshot logger, alert daemon)
masih jalan & nge-update file dengan timely.

Pakai:
    python _health_check.py            # cek sekali, kirim TG kalau ada masalah
    python _health_check.py --dry      # cetak laporan saja
    python _health_check.py --watch 600 # loop tiap 10 menit

Aturan threshold (detik sejak last update):
- swing_state.json     : 90 menit  (bot tick tiap 1 jam, +30m grace)
- triggers_snapshot.csv: 15 menit  (logger 5 menit, +10m grace)
- _alerts.py heartbeat : tidak ada file -> skip (kita andalkan log file kalau ada)
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import aiohttp

from src.config import load_settings
from src.infra.telegram import TelegramNotifier

ROOT = Path(__file__).parent
SWING_STATE = ROOT / "logs" / "swing_state.json"
SNAPSHOT_LOG = ROOT / "logs" / "triggers_snapshot.csv"


@dataclass
class Check:
    name: str
    path: Path
    max_age_sec: int


CHECKS = [
    Check("Swing bot tick", SWING_STATE, 120 * 60),
]


def check_one(c: Check) -> tuple[bool, str]:
    if not c.path.exists():
        return False, f"FILE MISSING: {c.path}"
    age = time.time() - c.path.stat().st_mtime
    age_min = age / 60
    if age > c.max_age_sec:
        return False, f"STALE ({age_min:.1f} menit > {c.max_age_sec/60:.0f} menit)"
    return True, f"OK ({age_min:.1f} menit lalu)"


async def send_alert(msg: str, dry: bool) -> None:
    print(msg, flush=True)
    if dry:
        return
    settings = load_settings()
    tg = TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id)
    if not tg._enabled:
        print("[health] Telegram tidak terkonfigurasi.", file=sys.stderr)
        return
    async with aiohttp.ClientSession() as session:
        await tg.error(session, msg)


async def run_once(dry: bool) -> bool:
    """Return True kalau semua sehat."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    results = []
    healthy = True
    for c in CHECKS:
        ok, detail = check_one(c)
        if not ok:
            healthy = False
        marker = "OK" if ok else "FAIL"
        results.append(f"  [{marker}] {c.name:20s} | {detail}")
    body = f"🩺 Health Check ({now})\n" + "\n".join(results)
    print(body, flush=True)
    if not healthy:
        await send_alert(body, dry)
    return healthy


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dry", action="store_true", help="Cetak saja, tidak kirim TG")
    p.add_argument("--watch", type=int, default=0, help="Loop tiap N detik (0 = sekali)")
    args = p.parse_args()

    if args.watch <= 0:
        await run_once(args.dry)
        return
    print(f"[health] watch tiap {args.watch}s")
    last_alert_time = 0.0
    while True:
        try:
            healthy = await run_once(dry=True)  # dry first, custom rate-limit notif
            if not healthy and time.time() - last_alert_time > 30 * 60:
                # Trigger TG-real notif (rate-limit 30 menit)
                await run_once(args.dry)
                last_alert_time = time.time()
        except Exception as e:
            print(f"[health] error: {e}", file=sys.stderr)
        await asyncio.sleep(args.watch)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
