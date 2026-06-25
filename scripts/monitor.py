"""Bot monitoring dashboard — ringkas status semua bot.

Aman dipanggil kapan saja, read-only. Tidak modify state apapun.

Usage:
    python -m scripts.monitor              # cetak ke terminal
    python -m scripts.monitor --json       # output JSON (untuk pipeline)
    python -m scripts.monitor --tail 24h   # batasi event ke 24 jam terakhir

Yang ditampilkan:
1. Process status (4 bot: DCA, Swing, Snapshot Logger, Alert Daemon)
2. State files (DCA + Swing): posisi terkini, last tick time
3. Trade activity (jumlah trade, win/loss kalau swing pakai round-trip)
4. Filter activity (berapa SELL diblok bull/MTF/BTC dari log meta)
5. Equity & P&L vs initial
6. Health: error count, network issues di events.csv
7. Anomaly: tick gap > 2 jam (bot stuck), state stale > 4 jam
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional


REPO_ROOT = Path(__file__).resolve().parent.parent
LOGS = REPO_ROOT / "logs"


# ── Process detection ────────────────────────────────────────────────────


def _detect_processes() -> dict:
    """Pakai PowerShell Get-CimInstance untuk dapat command line.

    Lebih reliable dari wmic (yang deprecated di Windows 11).
    Return dict dengan key: dca, swing, snapshot, alert, monitor. Value: count.
    """
    out = {"dca": 0, "swing": 0, "snapshot": 0, "alert": 0, "monitor": 0}
    try:
        # PowerShell oneliner, output 1 baris per process: <CommandLine>
        ps_cmd = (
            "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
            "ForEach-Object { $_.CommandLine }"
        )
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True, text=True, timeout=10,
        )
        text = result.stdout
    except Exception:
        return out

    for line in text.splitlines():
        line = line or ""
        if "accumulator_paper" in line:
            out["dca"] += 1
        elif "accumulator_swing_cli" in line:
            out["swing"] += 1
        elif "_snapshot_triggers" in line or "snapshot_log" in line:
            out["snapshot"] += 1
        elif "_alerts" in line:
            out["alert"] += 1
        elif "_monitor_daemon" in line:
            out["monitor"] += 1
    return out


# ── State file readers ───────────────────────────────────────────────────


@dataclass
class BotState:
    name: str
    process_count: int
    state_file_exists: bool = False
    eth: float = 0.0
    usdc: float = 0.0
    start_eth: float = 0.0
    start_usdc: float = 0.0
    last_update_ts: Optional[datetime] = None
    extra: dict = field(default_factory=dict)


def _read_dca_state() -> BotState:
    s = BotState(name="DCA", process_count=0)
    f = LOGS / "accumulator_state.json"
    if not f.exists():
        return s
    s.state_file_exists = True
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        port = data.get("paper_portfolio", {})
        s.eth = float(port.get("eth", 0))
        s.usdc = float(port.get("usdc", 0))
        s.start_usdc = float(port.get("start_usdc", 0))
        s.last_update_ts = _parse_iso(data.get("updated_at"))
        ps = data.get("policy_state", {})
        s.extra = {
            "last_weekly_buy_ts": ps.get("last_weekly_buy_ts"),
            "last_dip_24h_buy_ts": ps.get("last_dip_24h_buy_ts"),
            "last_dd_buy_ts": ps.get("last_dd_buy_ts"),
        }
    except Exception as e:
        s.extra["error"] = str(e)
    return s


def _read_swing_state() -> BotState:
    s = BotState(name="Swing", process_count=0)
    f = LOGS / "swing_state.json"
    if not f.exists():
        return s
    s.state_file_exists = True
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        port = data.get("paper_portfolio", {})
        s.eth = float(port.get("eth", 0))
        s.usdc = float(port.get("usdc", 0))
        s.start_eth = float(port.get("start_eth", 0))
        s.start_usdc = float(port.get("start_usdc", 0))
        s.last_update_ts = _parse_iso(data.get("updated_at"))
        ps = data.get("policy_state", {})
        s.extra = {
            "last_rsi": ps.get("last_rsi"),
            "sell_tranches_used": ps.get("sell_tranches_used"),
            "buy_tranches_used": ps.get("buy_tranches_used"),
            "shallow_tranches_used": ps.get("shallow_tranches_used"),
            "equity_peak_usd": ps.get("equity_peak_usd"),
            "emergency_stopped": ps.get("emergency_stopped", False),
            "emergency_reason": ps.get("emergency_reason", ""),
        }
    except Exception as e:
        s.extra["error"] = str(e)
    return s


def _parse_iso(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        # Hapus trailing Z if any, support +00:00
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None


# ── Trade activity (CSV log readers) ─────────────────────────────────────


def _count_trades_dca(since: Optional[datetime] = None) -> dict:
    f = LOGS / "accumulator_paper.csv"
    if not f.exists():
        return {"total": 0, "weekly": 0, "dip": 0, "dd": 0}
    counts = {"total": 0, "weekly": 0, "dip": 0, "dd": 0, "first_ts": None, "last_ts": None}
    try:
        with f.open("r", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            for r in reader:
                ts = _parse_iso(r.get("ts_utc"))
                if since and ts and ts < since:
                    continue
                counts["total"] += 1
                reason = r.get("reason", "")
                if reason == "weekly_dca":
                    counts["weekly"] += 1
                elif "dip" in reason:
                    counts["dip"] += 1
                elif "drawdown" in reason or "dd" in reason:
                    counts["dd"] += 1
                if ts:
                    if counts["first_ts"] is None:
                        counts["first_ts"] = ts
                    counts["last_ts"] = ts
    except Exception:
        pass
    return counts


def _count_trades_swing(since: Optional[datetime] = None) -> dict:
    f = LOGS / "swing_paper.csv"
    if not f.exists():
        return {"total": 0, "buys": 0, "sells": 0}
    counts = {"total": 0, "buys": 0, "sells": 0, "shallow": 0,
              "first_ts": None, "last_ts": None,
              "block_bull": 0, "block_btc": 0, "block_mtf": 0}
    try:
        with f.open("r", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            for r in reader:
                ts = _parse_iso(r.get("ts_utc"))
                if since and ts and ts < since:
                    continue
                action = (r.get("action") or "").lower()
                reason = r.get("reason", "")
                if action == "buy" or action == "sell":
                    counts["total"] += 1
                    if action == "buy":
                        counts["buys"] += 1
                        if "shallow" in reason:
                            counts["shallow"] += 1
                    elif action == "sell":
                        counts["sells"] += 1
                # Block reasons (kalau diset di action="hold" atau di reason field)
                if "bull_block_sell" in reason:
                    counts["block_bull"] += 1
                if "btc_block_sell" in reason:
                    counts["block_btc"] += 1
                if "mtf_block_sell" in reason:
                    counts["block_mtf"] += 1
                if ts:
                    if counts["first_ts"] is None:
                        counts["first_ts"] = ts
                    counts["last_ts"] = ts
    except Exception:
        pass
    return counts


# ── Health: events.csv error count ───────────────────────────────────────


def _count_events_errors(since: Optional[datetime] = None) -> dict:
    f = LOGS / "events.csv"
    if not f.exists():
        return {"total": 0, "error": 0, "warn": 0}
    counts = {"total": 0, "error": 0, "warn": 0, "last_error_msg": None, "last_error_ts": None}
    try:
        with f.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line: continue
                parts = line.split(",", 3)
                if len(parts) < 3:
                    continue
                ts = _parse_iso(parts[0])
                if since and ts and ts < since:
                    continue
                level = parts[1].upper() if len(parts) > 1 else ""
                msg = parts[3] if len(parts) >= 4 else ""
                counts["total"] += 1
                if "ERROR" in level:
                    counts["error"] += 1
                    if ts and (counts["last_error_ts"] is None or ts > counts["last_error_ts"]):
                        counts["last_error_ts"] = ts
                        counts["last_error_msg"] = msg[:120]
                elif "WARN" in level:
                    counts["warn"] += 1
    except Exception:
        pass
    return counts


# ── Output formatting ────────────────────────────────────────────────────


def _fmt_age(ts: Optional[datetime], now: datetime) -> str:
    if ts is None:
        return "n/a"
    delta = now - ts
    secs = int(delta.total_seconds())
    if secs < 60:
        return f"{secs}s ago"
    if secs < 3600:
        return f"{secs//60}m ago"
    if secs < 86400:
        return f"{secs//3600}h{(secs%3600)//60}m ago"
    return f"{secs//86400}d{(secs%86400)//3600}h ago"


def _try_get_eth_price() -> Optional[float]:
    """Coba ambil harga ETH dari log triggers_snapshot.csv (terbaru)."""
    f = LOGS / "triggers_snapshot.csv"
    if not f.exists():
        return None
    try:
        last = None
        with f.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("ts_utc"):
                    continue
                last = line
        if not last:
            return None
        parts = last.split(",")
        if len(parts) >= 2:
            return float(parts[1])
    except Exception:
        pass
    return None


def render_text(now: datetime, since: Optional[datetime]) -> str:
    out = []
    bar = "=" * 70

    # Process status
    procs = _detect_processes()
    out.append(bar)
    out.append(f"  BOT MONITORING DASHBOARD                                  ")
    out.append(f"  {now.strftime('%Y-%m-%d %H:%M:%S UTC')}")
    if since:
        out.append(f"  Tail: events sejak {since.strftime('%Y-%m-%d %H:%M UTC')}")
    out.append(bar)
    out.append("")
    out.append("PROCESS STATUS")
    out.append("-" * 70)
    bots = [
        ("DCA Bot",          procs["dca"],      2),
        ("Swing Bot",        procs["swing"],    2),
        ("Snapshot Logger",  procs["snapshot"], 2),
        ("Alert Daemon",     procs["alert"],    2),
        ("Monitor Daemon",   procs["monitor"],  2),
    ]
    for name, count, expected in bots:
        status = "OK" if count >= expected else ("DEGRADED" if count > 0 else "DOWN")
        out.append(f"  {name:<22} processes: {count}/{expected:<2}   [{status}]")
    out.append("")

    # Price ref (ETH dari snapshot)
    eth_price = _try_get_eth_price()
    if eth_price:
        out.append(f"ETH price (last snapshot): ${eth_price:,.2f}")
        out.append("")

    # DCA state
    dca = _read_dca_state()
    out.append("DCA BOT")
    out.append("-" * 70)
    if dca.state_file_exists:
        equity = dca.eth * (eth_price or 0) + dca.usdc
        pnl = (equity - dca.start_usdc) if dca.start_usdc else 0
        pnl_pct = (pnl / dca.start_usdc * 100) if dca.start_usdc else 0
        out.append(f"  Position    : {dca.eth:.6f} ETH + ${dca.usdc:,.2f} USDC")
        if eth_price:
            out.append(f"  Equity      : ${equity:,.2f}  (start ${dca.start_usdc:,.0f}, P&L {pnl:+,.2f} / {pnl_pct:+.2f}%)")
        out.append(f"  Last update : {_fmt_age(dca.last_update_ts, now)}")
        last_w = dca.extra.get("last_weekly_buy_ts")
        if last_w:
            try:
                w_dt = datetime.fromtimestamp(int(last_w), tz=timezone.utc)
                out.append(f"  Last weekly : {_fmt_age(w_dt, now)}")
            except Exception:
                pass
    else:
        out.append("  state file not found")
    # Trade counts
    dca_trades = _count_trades_dca(since)
    out.append(f"  Trades      : total {dca_trades.get('total',0)}  (weekly {dca_trades.get('weekly',0)}, dip {dca_trades.get('dip',0)}, dd {dca_trades.get('dd',0)})")
    out.append("")

    # Swing state
    sw = _read_swing_state()
    out.append("SWING BOT")
    out.append("-" * 70)
    if sw.state_file_exists:
        eq_start = sw.start_eth * (eth_price or 0) + sw.start_usdc
        eq = sw.eth * (eth_price or 0) + sw.usdc
        pnl = eq - eq_start
        pnl_pct = (pnl / eq_start * 100) if eq_start else 0
        out.append(f"  Position    : {sw.eth:.6f} ETH + ${sw.usdc:,.2f} USDC")
        if eth_price:
            out.append(f"  Equity      : ${eq:,.2f}  (start ${eq_start:,.0f}, P&L {pnl:+,.2f} / {pnl_pct:+.2f}%)")
        rsi_val = sw.extra.get("last_rsi")
        if rsi_val is not None:
            out.append(f"  Last RSI    : {rsi_val:.1f}")
        out.append(f"  Tranches    : sell {sw.extra.get('sell_tranches_used',0)} / buy {sw.extra.get('buy_tranches_used',0)} / shallow {sw.extra.get('shallow_tranches_used',0)}")
        out.append(f"  Last update : {_fmt_age(sw.last_update_ts, now)}")
        if sw.extra.get("emergency_stopped"):
            out.append(f"  ⚠ EMERGENCY STOP: {sw.extra.get('emergency_reason','')}")
    else:
        out.append("  state file not found")
    sw_trades = _count_trades_swing(since)
    out.append(f"  Trades      : total {sw_trades.get('total',0)}  (buy {sw_trades.get('buys',0)} [shallow {sw_trades.get('shallow',0)}], sell {sw_trades.get('sells',0)})")
    out.append(f"  SELL blocks : bull {sw_trades.get('block_bull',0)}  btc {sw_trades.get('block_btc',0)}  mtf {sw_trades.get('block_mtf',0)}")
    out.append("")

    # Health
    events = _count_events_errors(since)
    out.append("HEALTH")
    out.append("-" * 70)
    out.append(f"  Events total      : {events['total']}")
    out.append(f"  Errors            : {events['error']}")
    out.append(f"  Warnings          : {events['warn']}")
    if events.get("last_error_ts"):
        out.append(f"  Last error        : {_fmt_age(events['last_error_ts'], now)}")
        out.append(f"    msg             : {events.get('last_error_msg','')}")
    out.append("")

    # Anomalies
    issues = []
    for name, state in [("DCA", dca), ("Swing", sw)]:
        if not state.state_file_exists:
            continue
        if state.last_update_ts is None:
            issues.append(f"{name}: state has no timestamp")
            continue
        age_h = (now - state.last_update_ts).total_seconds() / 3600
        if age_h > 4:
            issues.append(f"{name}: state stale ({age_h:.1f}h since last update)")
    for name, count, expected in bots:
        if count < expected:
            issues.append(f"{name}: process count {count} < expected {expected}")
    # Cek error RECENT (1 hari) bukan total — historical errors di gecko
    # tidak relevan kalau bot sudah switch ke Binance.
    one_day_ago = now - timedelta(days=1)
    recent_events = _count_events_errors(one_day_ago)
    if recent_events["error"] > 5:
        issues.append(f"events.csv: {recent_events['error']} errors in last 24h — investigate")

    out.append("ANOMALIES")
    out.append("-" * 70)
    if issues:
        for i in issues:
            out.append(f"  [!] {i}")
    else:
        out.append("  none — all looks healthy")
    out.append("")
    out.append(bar)

    return "\n".join(out)


def render_json(now: datetime, since: Optional[datetime]) -> str:
    procs = _detect_processes()
    dca = _read_dca_state()
    sw = _read_swing_state()
    eth_price = _try_get_eth_price()
    payload = {
        "now": now.isoformat(),
        "since": since.isoformat() if since else None,
        "processes": procs,
        "eth_price": eth_price,
        "dca": {
            "eth": dca.eth, "usdc": dca.usdc, "start_usdc": dca.start_usdc,
            "last_update": dca.last_update_ts.isoformat() if dca.last_update_ts else None,
            "trades": _count_trades_dca(since),
        },
        "swing": {
            "eth": sw.eth, "usdc": sw.usdc,
            "start_eth": sw.start_eth, "start_usdc": sw.start_usdc,
            "last_rsi": sw.extra.get("last_rsi"),
            "tranches": {
                "sell": sw.extra.get("sell_tranches_used", 0),
                "buy": sw.extra.get("buy_tranches_used", 0),
                "shallow": sw.extra.get("shallow_tranches_used", 0),
            },
            "emergency_stopped": sw.extra.get("emergency_stopped", False),
            "last_update": sw.last_update_ts.isoformat() if sw.last_update_ts else None,
            "trades": _count_trades_swing(since),
        },
        "events": _count_events_errors(since),
    }
    return json.dumps(payload, indent=2, default=str)


# ── Main ─────────────────────────────────────────────────────────────────


def parse_tail(s: Optional[str]) -> Optional[timedelta]:
    if not s:
        return None
    m = re.match(r"^(\d+)([hdmw])$", s.strip().lower())
    if not m:
        raise ValueError(f"--tail format: <N><h|d|m|w>, e.g. 24h, 7d, 30m, 1w")
    n, unit = int(m.group(1)), m.group(2)
    if unit == "m":
        return timedelta(minutes=n)
    if unit == "h":
        return timedelta(hours=n)
    if unit == "d":
        return timedelta(days=n)
    if unit == "w":
        return timedelta(weeks=n)
    return None


def main():
    p = argparse.ArgumentParser(description="Bot monitoring dashboard")
    p.add_argument("--json", action="store_true", help="Output JSON instead of text")
    p.add_argument("--tail", help="Limit events to last N (e.g. 24h, 7d)", default=None)
    p.add_argument("--out", help="Write to file instead of stdout")
    args = p.parse_args()

    now = datetime.now(tz=timezone.utc)
    since = None
    if args.tail:
        try:
            delta = parse_tail(args.tail)
            since = now - delta
        except ValueError as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(2)

    if args.json:
        text = render_json(now, since)
    else:
        text = render_text(now, since)

    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"Wrote to {args.out}")
    else:
        print(text)


if __name__ == "__main__":
    main()
