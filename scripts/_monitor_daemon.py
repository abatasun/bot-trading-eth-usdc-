"""Monitor daemon — log status periodically + Telegram alerts.

Empat jadwal:
  - Hourly    : append snapshot ke logs/monitor_hourly.log (rolling)
  - Daily     : pukul 00:05 UTC kirim summary ke Telegram + tulis logs/daily_summary.txt
  - Anomaly   : check tiap 5 menit; kirim Telegram kalau ada masalah serius
  - Milestone : reminder roadmap pengembangan bot (day 7/14/30/60/90)

Anomaly criteria:
  - Process count rendah (bot DCA/Swing/Snapshot/Alert kurang dari 2 process each)
  - State stale > 4 jam (bot mungkin stuck/freeze)
  - Errors > 5 di 24h terakhir
  - Emergency stop active

Anti-spam: rate-limit Telegram alert untuk anomaly = 1 message per 30 menit
per condition. Cooldown reset saat condition recover.

Milestone state persistent di logs/monitor_reminders_sent.txt — restart aman,
reminder yang sudah dikirim tidak akan duplicate.

Run:
  python _monitor_daemon.py

Stop dengan Ctrl+C.
"""
from __future__ import annotations

import asyncio
import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Optional, Tuple

import aiohttp

from src.config import load_settings
from src.infra.telegram import TelegramNotifier
from scripts.monitor import (
    _detect_processes, _read_dca_state, _read_swing_state,
    _try_get_eth_price, _count_events_errors, render_text, render_json,
    _count_trades_dca, _count_trades_swing,
)


REPO_ROOT = Path(__file__).resolve().parent
LOGS = REPO_ROOT / "logs"
HOURLY_LOG = LOGS / "monitor_hourly.log"
DAILY_SUMMARY = LOGS / "monitor_daily_summary.txt"
REMINDER_STATE = LOGS / "monitor_reminders_sent.txt"

# Rate limiter for anomaly Telegrams
ANOMALY_COOLDOWN = timedelta(minutes=30)

# Milestones untuk reminder bot development roadmap
# (lihat NEXT_STEPS.md untuk detail full roadmap)
ROADMAP_START = datetime(2026, 5, 18, tzinfo=timezone.utc)  # bot development phase 1 mulai
MILESTONES = [
    (7,  "📅 Reminder Day 7", "Bot berjalan 1 minggu. Cek dashboard (monitor.bat) — apakah sehat? Lihat NEXT_STEPS.md untuk checklist."),
    (14, "📅 Reminder Day 14 (mid-point)", "Bot berjalan 2 minggu. Mid-point review: berapa trade? Live vs backtest match? Lihat NEXT_STEPS.md."),
    (30, "📅 PHASE 1 EVALUATION DUE", "30 hari live observation selesai. Time untuk full evaluation. BACA NEXT_STEPS.md → Phase 2 Review questions."),
    (60, "📅 Phase 3 reminder", "Sudah 60 hari. Kalau Phase 3 belum dimulai, pertimbangkan Tier 1 items: Take Profit logic, Position sizing dinamis."),
    (90, "📅 Phase 4 review", "3 bulan live. Pertimbangkan Tier 4: scaling — VPS deployment, multi-asset, atau yield farming idle USDC."),
]


def _setup_logger():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)],
    )


def _check_anomalies(now: datetime) -> Dict[str, str]:
    """Return dict {key: human_message} of currently-active anomalies."""
    issues: Dict[str, str] = {}
    procs = _detect_processes()
    bots = [
        ("dca",      "DCA Bot"),
        ("swing",    "Swing Bot"),
        ("snapshot", "Snapshot Logger"),
        ("alert",    "Alert Daemon"),
        # monitor itu adalah daemon ini sendiri — tidak alert dirinya sendiri.
    ]
    for key, name in bots:
        cnt = procs.get(key, 0)
        if cnt < 2:
            issues[f"proc_{key}"] = f"{name} process count {cnt} < 2"

    dca = _read_dca_state()
    sw = _read_swing_state()
    for label, st in [("dca", dca), ("swing", sw)]:
        if st.state_file_exists and st.last_update_ts:
            age_h = (now - st.last_update_ts).total_seconds() / 3600
            if age_h > 4:
                issues[f"stale_{label}"] = f"{st.name} state stale ({age_h:.1f}h)"
        if st.extra.get("emergency_stopped"):
            issues[f"emergency_{label}"] = (
                f"{st.name} EMERGENCY STOP: {st.extra.get('emergency_reason','')}"
            )

    one_day_ago = now - timedelta(days=1)
    ev = _count_events_errors(one_day_ago)
    if ev["error"] > 5:
        issues["errors_24h"] = (
            f"events.csv has {ev['error']} errors in last 24h "
            f"(last: {ev.get('last_error_msg','')})"
        )
    return issues


def _hourly_snapshot(now: datetime) -> str:
    """One-line summary untuk hourly log."""
    procs = _detect_processes()
    dca = _read_dca_state()
    sw = _read_swing_state()
    eth_price = _try_get_eth_price()

    dca_eq = dca.eth * (eth_price or 0) + dca.usdc if dca.state_file_exists else 0
    sw_eq = sw.eth * (eth_price or 0) + sw.usdc if sw.state_file_exists else 0

    # Count active anomalies
    anomalies = _check_anomalies(now)

    parts = [
        now.isoformat(timespec="seconds"),
        f"eth=${eth_price:.2f}" if eth_price else "eth=n/a",
        f"procs={procs['dca']}+{procs['swing']}+{procs['snapshot']}+{procs['alert']}",
        f"dca_eq=${dca_eq:.2f}",
        f"dca_pos={dca.eth:.6f}E+${dca.usdc:.2f}",
        f"sw_eq=${sw_eq:.2f}",
        f"sw_pos={sw.eth:.6f}E+${sw.usdc:.2f}",
        f"sw_rsi={(sw.extra.get('last_rsi') or 0):.1f}",
        f"anomalies={len(anomalies)}",
    ]
    return " | ".join(parts)


def _daily_summary_text(now: datetime) -> str:
    """Generate daily summary text (untuk Telegram + file)."""
    yesterday = now - timedelta(days=1)
    # Prefer rich text dari render_text, tapi pendekkan untuk Telegram
    full = render_text(now, yesterday)

    # Tambahkan ringkas khusus daily
    procs = _detect_processes()
    dca = _read_dca_state()
    sw = _read_swing_state()
    dca_trades = _count_trades_dca(yesterday)
    sw_trades = _count_trades_swing(yesterday)
    eth_price = _try_get_eth_price()

    dca_eq = dca.eth * (eth_price or 0) + dca.usdc if dca.state_file_exists else 0
    sw_eq = sw.eth * (eth_price or 0) + sw.usdc if sw.state_file_exists else 0

    lines = [
        f"📊 Daily Summary {now.strftime('%Y-%m-%d')}",
        "",
        f"ETH: ${eth_price:.2f}" if eth_price else "ETH: n/a",
        "",
        f"🟢 Process: DCA={procs['dca']}/2 SW={procs['swing']}/2 "
        f"SNP={procs['snapshot']}/2 ALR={procs['alert']}/2",
        "",
        f"💰 DCA: {dca.eth:.6f} ETH + ${dca.usdc:,.2f} = ${dca_eq:,.2f}",
        f"  Trades 24h: {dca_trades.get('total',0)} "
        f"(weekly={dca_trades.get('weekly',0)} dip={dca_trades.get('dip',0)} dd={dca_trades.get('dd',0)})",
        "",
        f"💱 Swing: {sw.eth:.6f} ETH + ${sw.usdc:,.2f} = ${sw_eq:,.2f}",
        f"  RSI: {sw.extra.get('last_rsi',0):.1f}",
        f"  Trades 24h: {sw_trades.get('total',0)} "
        f"(buy={sw_trades.get('buys',0)} sell={sw_trades.get('sells',0)})",
        f"  SELL blocks 24h: bull={sw_trades.get('block_bull',0)} "
        f"btc={sw_trades.get('block_btc',0)} mtf={sw_trades.get('block_mtf',0)}",
    ]

    issues = _check_anomalies(now)
    if issues:
        lines.append("")
        lines.append(f"⚠ Anomalies: {len(issues)}")
        for v in list(issues.values())[:5]:
            lines.append(f"  - {v}")
    else:
        lines.append("")
        lines.append("✅ All healthy.")

    short = "\n".join(lines)
    return short, full


def _load_reminders_sent() -> set:
    """Load set of milestone day numbers yang sudah dikirim."""
    if not REMINDER_STATE.exists():
        return set()
    try:
        text = REMINDER_STATE.read_text(encoding="utf-8")
        return {int(x.strip()) for x in text.split() if x.strip().isdigit()}
    except Exception:
        return set()


def _save_reminders_sent(sent: set) -> None:
    REMINDER_STATE.write_text("\n".join(str(d) for d in sorted(sent)) + "\n",
                              encoding="utf-8")


def _check_due_milestones(now: datetime, sent: set) -> list:
    """Return list of (day, title, msg) untuk milestones yang due."""
    due = []
    elapsed_days = (now - ROADMAP_START).total_seconds() / 86400
    for day, title, msg in MILESTONES:
        if elapsed_days >= day and day not in sent:
            due.append((day, title, msg))
    return due


async def _run_loop():
    settings = load_settings()
    tg = TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id)
    logger = logging.getLogger("monitor_daemon")
    logger.info("Monitor daemon started. Telegram %s.",
                "enabled" if tg._enabled else "disabled (no token)")

    LOGS.mkdir(exist_ok=True)
    HOURLY_LOG.touch(exist_ok=True)

    last_hourly: Optional[datetime] = None
    last_daily: Optional[datetime] = None
    anomaly_last_sent: Dict[str, datetime] = {}
    anomaly_last_active: Dict[str, datetime] = {}

    # Track milestone reminders yang sudah dikirim (persistent ke file)
    reminders_sent = _load_reminders_sent()

    async with aiohttp.ClientSession() as session:
        # Initial start notification
        try:
            await tg.info(session, "monitor_daemon started")
        except Exception:
            pass

        while True:
            try:
                now = datetime.now(tz=timezone.utc)

                # ── Hourly snapshot ─────────────────────────────────────
                if last_hourly is None or (now - last_hourly).total_seconds() >= 3600:
                    line = _hourly_snapshot(now)
                    with HOURLY_LOG.open("a", encoding="utf-8") as f:
                        f.write(line + "\n")
                    logger.info("hourly: %s", line)
                    last_hourly = now

                # ── Daily summary 00:05 UTC ──────────────────────────────
                # Cek: hari ini sudah dijalankan?
                today_key = now.strftime("%Y-%m-%d")
                last_daily_key = last_daily.strftime("%Y-%m-%d") if last_daily else None
                if (now.hour == 0 and now.minute >= 5
                    and today_key != last_daily_key):
                    short, full = _daily_summary_text(now)
                    DAILY_SUMMARY.write_text(full, encoding="utf-8")
                    if tg._enabled:
                        await tg.send(session, short)
                    logger.info("daily summary written")
                    last_daily = now

                # ── Milestone reminders (roadmap) ────────────────────────
                # Cek hari ke-N dari ROADMAP_START. Send via Telegram once.
                due = _check_due_milestones(now, reminders_sent)
                for day, title, msg in due:
                    full_msg = (
                        f"{title}\n\n{msg}\n\n"
                        f"Roadmap day: {day}\n"
                        f"File: NEXT_STEPS.md di repo root"
                    )
                    if tg._enabled:
                        await tg.send(session, full_msg)
                    logger.info("milestone reminder sent: day=%d", day)
                    reminders_sent.add(day)
                    _save_reminders_sent(reminders_sent)

                # ── Anomaly check (every iteration = 5 menit) ────────────
                issues = _check_anomalies(now)
                # Track which are newly active vs already sent
                for key, msg in issues.items():
                    last_sent = anomaly_last_sent.get(key)
                    if last_sent is None or (now - last_sent) >= ANOMALY_COOLDOWN:
                        if tg._enabled:
                            await tg.error(session, f"⚠ {msg}")
                        logger.warning("ANOMALY: %s", msg)
                        anomaly_last_sent[key] = now
                    anomaly_last_active[key] = now

                # Recovery notifications (state berubah dari issue → clear)
                resolved = []
                for key, last_act in list(anomaly_last_active.items()):
                    if key not in issues:
                        # Was active, now resolved
                        if (now - last_act).total_seconds() >= 300:  # confirm 5min
                            resolved.append(key)
                for key in resolved:
                    anomaly_last_active.pop(key, None)
                    anomaly_last_sent.pop(key, None)
                    if tg._enabled:
                        await tg.info(session, f"✅ Resolved: {key}")
                    logger.info("RESOLVED: %s", key)

            except Exception as e:
                logger.exception("monitor loop error: %s", e)

            # Sleep 5 minutes
            await asyncio.sleep(300)


def main():
    _setup_logger()
    try:
        asyncio.run(_run_loop())
    except KeyboardInterrupt:
        print("\nMonitor daemon stopped.")


if __name__ == "__main__":
    main()
