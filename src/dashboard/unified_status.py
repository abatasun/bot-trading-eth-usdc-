"""Unified Bot Status Dashboard — satu view untuk semua bots.

Membaca semua state files dan log CSV dari setiap bot yang berjalan
dan menampilkan ringkasan dalam satu tabel Rich yang terstruktur.

Bots yang ditampilkan:
  1. DCA Bot (accumulator)
  2. Swing Accumulator
  3. ML Scalper
  4. Grid Bot
  5. Top Detector Daemon
  6. Bottom Detector Daemon
  7. Monitor Daemon
  8. Alert Daemon

Cara pakai:
    python -m src.dashboard.unified_status
    python -m src.dashboard.unified_status --refresh 5    # auto-refresh tiap 5 detik
    python -m src.dashboard.unified_status --json         # output JSON
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


# ── Data structures ────────────────────────────────────────────────────────────

@dataclass
class BotMetrics:
    """Metrics untuk satu bot."""

    name: str
    mode: str = "unknown"          # paper / live / daemon
    status: str = "unknown"        # running / stale / error / stopped
    equity_usd: Optional[float] = None
    initial_equity_usd: Optional[float] = None
    return_pct: Optional[float] = None
    eth_balance: Optional[float] = None
    usdc_balance: Optional[float] = None
    total_trades: int = 0
    wins: int = 0
    losses: int = 0
    win_rate: Optional[float] = None
    last_trade_ts: Optional[int] = None
    last_update_ts: Optional[int] = None
    errors_24h: int = 0
    notes: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)

    @property
    def is_stale(self) -> bool:
        """True jika tidak ada update dalam 2 jam (120 menit)."""
        if self.last_update_ts is None:
            return True
        age_minutes = (time.time() - self.last_update_ts) / 60.0
        return age_minutes > 120.0

    @property
    def age_str(self) -> str:
        """Waktu sejak update terakhir."""
        if self.last_update_ts is None:
            return "—"
        age_s = time.time() - self.last_update_ts
        if age_s < 60:
            return f"{age_s:.0f}s"
        if age_s < 3600:
            return f"{age_s/60:.0f}m"
        return f"{age_s/3600:.1f}h"

    @property
    def last_trade_str(self) -> str:
        if self.last_trade_ts is None:
            return "—"
        age_s = time.time() - self.last_trade_ts
        if age_s < 3600:
            return f"{age_s/60:.0f}m ago"
        if age_s < 86400:
            return f"{age_s/3600:.1f}h ago"
        return f"{age_s/86400:.1f}d ago"

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "mode": self.mode,
            "status": self.status,
            "equity_usd": self.equity_usd,
            "return_pct": self.return_pct,
            "eth_balance": self.eth_balance,
            "usdc_balance": self.usdc_balance,
            "total_trades": self.total_trades,
            "win_rate": self.win_rate,
            "last_trade": self.last_trade_str,
            "age": self.age_str,
            "errors_24h": self.errors_24h,
            "notes": self.notes,
        }


# ── Bot readers ────────────────────────────────────────────────────────────────

def _read_json_safe(path: Path) -> Optional[dict]:
    """Load JSON file, return None jika tidak ada atau rusak."""
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return None


def _read_trades_csv(csv_path: Path, initial_equity: float = 0.0) -> dict:
    """Baca CSV trade log dan hitung statistik dasar."""
    stats = {
        "total_trades": 0,
        "wins": 0,
        "losses": 0,
        "last_trade_ts": None,
        "errors": 0,
    }
    if not csv_path.exists():
        return stats

    try:
        with open(csv_path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            rows = list(reader)

        if not rows:
            return stats

        stats["total_trades"] = len(rows)

        # Cari timestamp terakhir
        ts_keys = ["timestamp", "ts", "time"]
        last_row = rows[-1]
        for k in ts_keys:
            if k in last_row:
                try:
                    val = last_row[k]
                    if isinstance(val, str) and "T" in val:
                        # ISO format
                        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
                        stats["last_trade_ts"] = int(dt.timestamp())
                    else:
                        stats["last_trade_ts"] = int(float(val))
                    break
                except Exception:
                    pass

        # Hitung errors (rows yang punya 'error' di reason)
        for row in rows:
            reason = row.get("reason", row.get("event", "")).lower()
            if "error" in reason or "fail" in reason:
                stats["errors"] += 1

    except Exception as e:
        logger.debug("Gagal baca CSV %s: %s", csv_path, e)

    return stats


def read_swing_bot(base_dir: Path) -> BotMetrics:
    """Baca status Swing Accumulator."""
    m = BotMetrics(name="Swing Accumulator", mode="paper")

    # State file
    state_paths = [
        base_dir / "data" / "swing_state.json",
        base_dir / "data" / "accumulator_swing_state.json",
    ]
    state = None
    for p in state_paths:
        state = _read_json_safe(p)
        if state:
            m.last_update_ts = int(p.stat().st_mtime)
            break

    if state:
        m.eth_balance = state.get("eth_balance")
        m.usdc_balance = state.get("usdc_balance")
        m.mode = state.get("mode", "paper")

        # Hitung equity
        price = state.get("last_price", state.get("eth_price_usd", 0))
        if m.eth_balance is not None and m.usdc_balance is not None and price:
            m.equity_usd = m.eth_balance * price + m.usdc_balance

        if state.get("emergency_stopped"):
            m.status = "error"
            m.notes = f"Emergency stop: {state.get('emergency_reason', '')}"
        else:
            m.status = "stale" if m.is_stale else "running"

    # Trade CSV
    csv_path = base_dir / "logs" / "trades_history.csv"
    csv_stats = _read_trades_csv(csv_path)
    m.total_trades = csv_stats["total_trades"]
    if csv_stats["last_trade_ts"]:
        m.last_trade_ts = csv_stats["last_trade_ts"]

    return m


def read_dca_bot(base_dir: Path) -> BotMetrics:
    """Baca status DCA/Accumulator Bot."""
    m = BotMetrics(name="DCA Bot", mode="paper")

    state_paths = [
        base_dir / "data" / "accumulator_state.json",
        base_dir / "data" / "dca_state.json",
    ]
    state = None
    for p in state_paths:
        state = _read_json_safe(p)
        if state:
            m.last_update_ts = int(p.stat().st_mtime)
            break

    if state:
        m.eth_balance = state.get("eth_balance")
        m.usdc_balance = state.get("usdc_balance")
        m.mode = state.get("mode", "paper")

        price = state.get("last_price", state.get("eth_price_usd", 0))
        if m.eth_balance is not None and m.usdc_balance is not None and price:
            m.equity_usd = m.eth_balance * price + m.usdc_balance

        m.status = "stale" if m.is_stale else "running"
    else:
        m.status = "stopped"

    # Trade CSV
    csv_paths = [
        base_dir / "logs" / "accumulator_trades.csv",
        base_dir / "logs" / "dca_trades.csv",
    ]
    for cp in csv_paths:
        if cp.exists():
            csv_stats = _read_trades_csv(cp)
            m.total_trades = csv_stats["total_trades"]
            if csv_stats["last_trade_ts"]:
                m.last_trade_ts = csv_stats["last_trade_ts"]
            break

    return m


def read_ml_scalper(base_dir: Path) -> BotMetrics:
    """Baca status ML Scalper."""
    m = BotMetrics(name="ML Scalper", mode="paper")

    state_paths = [
        base_dir / "data" / "ml_scalper_state.json",
        base_dir / "data" / "scalper_state.json",
    ]
    state = None
    for p in state_paths:
        state = _read_json_safe(p)
        if state:
            m.last_update_ts = int(p.stat().st_mtime)
            break

    if state:
        m.mode = state.get("trading_mode", "paper")
        model_trained = state.get("model_trained", False)
        m.total_trades = state.get("total_buys", 0) + state.get("total_sells", 0)

        if state.get("emergency_stopped"):
            m.status = "error"
            m.notes = f"Emergency: {state.get('emergency_reason', '')}"
        elif not model_trained:
            m.status = "stopped"
            m.notes = "Model belum ditraining"
        else:
            m.status = "stale" if m.is_stale else "running"
    else:
        m.status = "stopped"
        m.notes = "State file tidak ditemukan"

    # Validasi gate status
    val_path = base_dir / "data" / "ml_scalper_validation.json"
    val = _read_json_safe(val_path)
    if val:
        passed = val.get("passed", False)
        if not passed and m.mode == "live":
            m.notes += " | ⚠️ Validation FAILED"
    else:
        m.notes += " | Belum divalidasi"

    # Trade log
    csv_path = base_dir / "logs" / "ml_scalper_trades.csv"
    if csv_path.exists():
        csv_stats = _read_trades_csv(csv_path)
        if csv_stats["total_trades"] > 0:
            m.total_trades = csv_stats["total_trades"]
        if csv_stats["last_trade_ts"]:
            m.last_trade_ts = csv_stats["last_trade_ts"]

    return m


def read_daemon(base_dir: Path, name: str, log_pattern: str) -> BotMetrics:
    """Baca status generic daemon dari log file."""
    m = BotMetrics(name=name, mode="daemon")

    # Cari log file terbaru yang cocok
    log_dir = base_dir / "logs"
    log_files = list(log_dir.glob(log_pattern)) if log_dir.exists() else []

    if log_files:
        latest = max(log_files, key=lambda p: p.stat().st_mtime)
        m.last_update_ts = int(latest.stat().st_mtime)

        age_minutes = (time.time() - m.last_update_ts) / 60.0
        if age_minutes < 10:
            m.status = "running"
        elif age_minutes < 120:
            m.status = "stale"
            m.notes = f"Terakhir aktif {m.age_str}"
        else:
            m.status = "stopped"
    else:
        m.status = "stopped"
        m.notes = "Log tidak ditemukan"

    return m


def read_snapshot_logger(base_dir: Path) -> BotMetrics:
    """Baca status Snapshot Logger."""
    m = BotMetrics(name="Snapshot Logger", mode="daemon")

    snapshot_files = list((base_dir / "data").glob("snapshot_*.json")) if (
        base_dir / "data"
    ).exists() else []

    if not snapshot_files:
        snapshot_files = list((base_dir / "logs").glob("snapshot_*.json")) if (
            base_dir / "logs"
        ).exists() else []

    if snapshot_files:
        latest = max(snapshot_files, key=lambda p: p.stat().st_mtime)
        m.last_update_ts = int(latest.stat().st_mtime)
        age_m = (time.time() - m.last_update_ts) / 60.0
        m.status = "running" if age_m < 10 else ("stale" if age_m < 60 else "stopped")
        m.notes = f"{len(snapshot_files)} snapshots"
    else:
        m.status = "stopped"
        m.notes = "Tidak ada snapshot"

    return m


def read_events_errors(base_dir: Path) -> int:
    """Hitung jumlah error di events.csv dalam 24 jam terakhir."""
    events_path = base_dir / "logs" / "events.csv"
    if not events_path.exists():
        return 0

    cutoff = time.time() - 86400
    errors = 0
    try:
        with open(events_path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                ts_raw = row.get("timestamp", row.get("ts", ""))
                try:
                    if "T" in str(ts_raw):
                        dt = datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00"))
                        ts = dt.timestamp()
                    else:
                        ts = float(ts_raw)
                except Exception:
                    ts = 0

                if ts > cutoff:
                    event = row.get("event", row.get("type", "")).lower()
                    if "error" in event or "fail" in event or "exception" in event:
                        errors += 1
    except Exception:
        pass

    return errors


# ── Main aggregator ───────────────────────────────────────────────────────────

def collect_all_metrics(base_dir: Optional[Path] = None) -> List[BotMetrics]:
    """Kumpulkan metrics semua bots."""
    base_dir = base_dir or Path(".")

    bots: List[BotMetrics] = []

    # Trading bots
    bots.append(read_swing_bot(base_dir))
    bots.append(read_dca_bot(base_dir))
    bots.append(read_ml_scalper(base_dir))

    # Daemons
    bots.append(read_snapshot_logger(base_dir))
    bots.append(read_daemon(base_dir, "Alert Daemon", "alert_*.log"))
    bots.append(read_daemon(base_dir, "Monitor Daemon", "monitor_*.log"))
    bots.append(read_daemon(base_dir, "Top Detector", "top_detector_*.log"))
    bots.append(read_daemon(base_dir, "Bottom Detector", "bottom_detector_*.log"))

    # Tambahkan error count global ke setiap trading bot
    errors_24h = read_events_errors(base_dir)
    for bot in bots[:3]:  # Trading bots saja
        bot.errors_24h = errors_24h

    return bots


def print_rich_table(bots: List[BotMetrics]) -> None:
    """Tampilkan tabel Rich yang menarik."""
    try:
        from rich.console import Console
        from rich.table import Table
        from rich.text import Text
        from rich import box
        from rich.panel import Panel
        from rich.columns import Columns
        import rich
    except ImportError:
        print_plain(bots)
        return

    console = Console()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # Header
    console.print(Panel.fit(
        f"[bold cyan]🤖 BOT STATUS DASHBOARD[/bold cyan]\n"
        f"[dim]{now_str}[/dim]",
        border_style="cyan",
    ))

    # ── Tabel Trading Bots ──────────────────────────────────────────────
    trading_bots = [b for b in bots if b.mode in ("paper", "live")]
    daemon_bots = [b for b in bots if b.mode == "daemon"]

    table = Table(
        title="Trading Bots",
        box=box.ROUNDED,
        border_style="blue",
        header_style="bold cyan",
        show_footer=False,
    )
    table.add_column("Bot", style="bold white", width=20)
    table.add_column("Mode", width=6)
    table.add_column("Status", width=10)
    table.add_column("Equity USD", justify="right", width=12)
    table.add_column("Return %", justify="right", width=9)
    table.add_column("ETH", justify="right", width=10)
    table.add_column("USDC", justify="right", width=10)
    table.add_column("Trades", justify="right", width=7)
    table.add_column("Last Trade", width=12)
    table.add_column("Update", width=8)
    table.add_column("Errors 24h", justify="right", width=10)

    for bot in trading_bots:
        # Status color
        status_map = {
            "running": "[green]● running[/green]",
            "stale": "[yellow]⚠ stale[/yellow]",
            "error": "[red]✗ error[/red]",
            "stopped": "[dim]○ stopped[/dim]",
            "unknown": "[dim]? unknown[/dim]",
        }
        status_str = status_map.get(bot.status, bot.status)

        eq_str = f"${bot.equity_usd:,.2f}" if bot.equity_usd is not None else "—"
        ret_str = (
            f"[green]+{bot.return_pct:.2f}%[/green]" if bot.return_pct is not None and bot.return_pct >= 0
            else f"[red]{bot.return_pct:.2f}%[/red]" if bot.return_pct is not None
            else "—"
        )
        eth_str = f"{bot.eth_balance:.4f}" if bot.eth_balance is not None else "—"
        usdc_str = f"${bot.usdc_balance:,.0f}" if bot.usdc_balance is not None else "—"
        err_str = (
            f"[red]{bot.errors_24h}[/red]" if bot.errors_24h > 0
            else f"[green]0[/green]"
        )

        table.add_row(
            bot.name,
            bot.mode,
            status_str,
            eq_str,
            ret_str,
            eth_str,
            usdc_str,
            str(bot.total_trades),
            bot.last_trade_str,
            bot.age_str,
            err_str,
        )

    console.print(table)

    # ── Tabel Daemons ────────────────────────────────────────────────────
    daemon_table = Table(
        title="Daemons & Background Services",
        box=box.SIMPLE,
        border_style="dim blue",
        header_style="bold dim",
    )
    daemon_table.add_column("Service", style="white", width=22)
    daemon_table.add_column("Status", width=12)
    daemon_table.add_column("Last Update", width=12)
    daemon_table.add_column("Notes", width=40)

    for bot in daemon_bots:
        status_map = {
            "running": "[green]● running[/green]",
            "stale": "[yellow]⚠ stale[/yellow]",
            "stopped": "[dim]○ stopped[/dim]",
        }
        status_str = status_map.get(bot.status, bot.status)
        daemon_table.add_row(
            bot.name,
            status_str,
            bot.age_str,
            bot.notes or "—",
        )

    console.print(daemon_table)

    # ── Ringkasan kesehatan ───────────────────────────────────────────────
    total_errors = sum(b.errors_24h for b in trading_bots)
    running_count = sum(1 for b in bots if b.status == "running")
    stale_count = sum(1 for b in bots if b.status == "stale")
    error_count = sum(1 for b in bots if b.status == "error")

    health_color = "green" if error_count == 0 and stale_count == 0 else (
        "yellow" if error_count == 0 else "red"
    )
    console.print(
        f"\n[{health_color}]Health Summary: "
        f"{running_count} running, {stale_count} stale, {error_count} error | "
        f"Events errors (24h): {total_errors}[/{health_color}]"
    )

    # Notes
    for bot in bots:
        if bot.notes:
            console.print(f"  [dim]• {bot.name}: {bot.notes}[/dim]")


def print_plain(bots: List[BotMetrics]) -> None:
    """Fallback plain text output (tanpa Rich)."""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print("=" * 70)
    print(f"  BOT STATUS DASHBOARD — {now_str}")
    print("=" * 70)

    for bot in bots:
        eq = f"${bot.equity_usd:,.2f}" if bot.equity_usd else "N/A"
        print(
            f"  {bot.name:22s} [{bot.mode:5s}] {bot.status:8s} "
            f"eq={eq:10s} trades={bot.total_trades:4d} "
            f"last={bot.last_trade_str:12s} age={bot.age_str}"
        )
        if bot.notes:
            print(f"    NOTE: {bot.notes}")

    print("=" * 70)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Unified status dashboard untuk semua trading bots"
    )
    parser.add_argument(
        "--refresh",
        type=int,
        default=0,
        metavar="SECONDS",
        help="Auto-refresh interval (0 = tampil sekali lalu keluar)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output JSON (untuk scripting)",
    )
    parser.add_argument(
        "--dir",
        default=".",
        metavar="PATH",
        help="Base directory project (default: cwd)",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.WARNING)
    base_dir = Path(args.dir).resolve()

    if args.json:
        bots = collect_all_metrics(base_dir)
        print(json.dumps([b.to_dict() for b in bots], indent=2))
        return 0

    # Display loop
    try:
        if args.refresh > 0:
            import os
            while True:
                os.system("cls" if sys.platform == "win32" else "clear")
                bots = collect_all_metrics(base_dir)
                print_rich_table(bots)
                print(f"\n  Auto-refresh tiap {args.refresh}s. Ctrl+C untuk keluar.")
                time.sleep(args.refresh)
        else:
            bots = collect_all_metrics(base_dir)
            print_rich_table(bots)
    except KeyboardInterrupt:
        print("\nDihentikan.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
