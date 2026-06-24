"""CLI untuk menjalankan accumulator dalam paper mode.

Subkomando:

- ``run``    : jalankan loop, tick tiap interval (default 1 jam).
              State persistent di ``logs/accumulator_state.json``.
              Aksi dicatat ke ``logs/accumulator_paper.csv``.

- ``tick``   : jalankan SATU tick saja lalu keluar. Cocok untuk cron
              job atau scheduler eksternal.

- ``status`` : cetak ringkasan state saat ini (saldo paper, riwayat).

- ``reset``  : hapus state. Confirm via ``--yes`` agar tidak terhapus
              tanpa sengaja.

Jalankan paper mode di latar belakang (Linux/macOS):

    python -m src.accumulator_paper run \\
        --usdc 6300 --weekly-usd 200 --dip-usd 300 --dd-usd 500

Windows: terminal harus tetap terbuka, atau pakai Task Scheduler dengan
sub-command ``tick`` setiap 1 jam.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import logging
import sys
from pathlib import Path
from typing import List, Optional

import aiohttp

from src.accumulator.policy import AccumulatorConfig
from src.accumulator.runner import RunnerOptions, _tick, run_loop
from src.accumulator.state_store import StoredState, load_state, save_state, PaperPortfolio
from src.backtest.costs import CostModel
from src.config import load_settings


DEFAULT_STATE = Path("./logs/accumulator_state.json")
DEFAULT_LOG = Path("./logs/accumulator_paper.csv")


def _add_policy_args(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("policy: weekly DCA")
    g.add_argument("--weekly-usd", type=float, default=200.0)
    g.add_argument("--weekly-days", type=int, default=7)
    g.add_argument("--no-weekly", action="store_true")

    g = p.add_argument_group("policy: dip 24h")
    g.add_argument("--dip-pct", type=float, default=6.0)
    g.add_argument("--dip-usd", type=float, default=300.0)
    g.add_argument("--dip-cooldown-h", type=float, default=24.0)
    g.add_argument("--no-dip", action="store_true")

    g = p.add_argument_group("policy: drawdown")
    g.add_argument("--dd-pct", type=float, default=12.0)
    g.add_argument("--dd-lookback-d", type=int, default=30)
    g.add_argument("--dd-usd", type=float, default=500.0)
    g.add_argument("--dd-cooldown-h", type=float, default=48.0)
    g.add_argument("--no-dd", action="store_true")


def _build_cfg(args: argparse.Namespace) -> AccumulatorConfig:
    return AccumulatorConfig(
        weekly_usd=args.weekly_usd,
        weekly_interval_days=args.weekly_days,
        enable_weekly=not args.no_weekly,
        dip_24h_pct=args.dip_pct,
        dip_24h_usd=args.dip_usd,
        dip_24h_cooldown_hours=args.dip_cooldown_h,
        enable_dip_24h=not args.no_dip,
        dd_pct=args.dd_pct,
        dd_lookback_days=args.dd_lookback_d,
        dd_usd=args.dd_usd,
        dd_cooldown_hours=args.dd_cooldown_h,
        enable_dd=not args.no_dd,
    )


def _build_runner_opts(args: argparse.Namespace) -> RunnerOptions:
    return RunnerOptions(
        state_path=Path(args.state),
        log_path=Path(args.log),
        poll_seconds=args.poll_seconds,
        candle_limit=args.candle_limit,
        mode="paper",
        start_usdc=args.usdc,
    )


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Accumulator paper mode runner")
    p.add_argument("--state", default=str(DEFAULT_STATE), help="Path state JSON")
    p.add_argument("--log", default=str(DEFAULT_LOG), help="Path log CSV")
    p.add_argument("--debug", action="store_true")

    sub = p.add_subparsers(dest="cmd", required=True)

    s_run = sub.add_parser("run", help="Loop terus, tick tiap interval")
    s_run.add_argument("--usdc", type=float, default=6300.0, help="Modal USDC awal (init only)")
    s_run.add_argument("--poll-seconds", type=float, default=3600.0, help="Interval tick (default 1h)")
    s_run.add_argument("--candle-limit", type=int, default=2000)
    _add_policy_args(s_run)

    s_tick = sub.add_parser("tick", help="Eksekusi 1 tick saja, lalu keluar")
    s_tick.add_argument("--usdc", type=float, default=6300.0)
    s_tick.add_argument("--candle-limit", type=int, default=2000)
    s_tick.add_argument("--poll-seconds", type=float, default=3600.0)  # tidak dipakai tapi keep API
    _add_policy_args(s_tick)

    sub.add_parser("status", help="Tampilkan ringkasan state & log")

    s_reset = sub.add_parser("reset", help="Hapus state file (PERINGATAN)")
    s_reset.add_argument("--yes", action="store_true", help="Konfirmasi penghapusan")

    return p.parse_args()


def _setup_logging(debug: bool) -> None:
    level = logging.DEBUG if debug else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


async def _cmd_run(args: argparse.Namespace) -> None:
    settings = load_settings()
    cfg = _build_cfg(args)
    opts = _build_runner_opts(args)
    print(f"[paper] State: {opts.state_path}")
    print(f"[paper] Log : {opts.log_path}")
    print(f"[paper] Modal awal (init only): ${opts.start_usdc:,.0f}")
    print(f"[paper] Tick tiap {opts.poll_seconds}s. Ctrl+C untuk berhenti.")
    await run_loop(settings, cfg, opts)


async def _cmd_tick(args: argparse.Namespace) -> None:
    settings = load_settings()
    cfg = _build_cfg(args)
    opts = _build_runner_opts(args)
    state = load_state(opts.state_path) or StoredState(mode="paper")
    costs = CostModel.from_settings(settings)
    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        await _tick(session, settings, cfg, state, costs, opts)


def _cmd_status(args: argparse.Namespace) -> None:
    state = load_state(Path(args.state))
    if state is None:
        print(f"State file '{args.state}' tidak ada / belum dibuat.")
        return
    bar = "=" * 60
    print(bar)
    print(f"  ACCUMULATOR STATE   ({args.state})")
    print(bar)
    print(f"  Mode             : {state.mode}")
    print(f"  Updated at (UTC) : {state.updated_at or 'unknown'}")
    if state.paper_portfolio:
        pp = state.paper_portfolio
        print(f"  Modal awal       : ${pp.start_usdc:,.2f}")
        print(f"  Saldo ETH        : {pp.eth:.6f}")
        print(f"  Saldo USDC       : ${pp.usdc:,.2f}")
    ps = state.policy_state
    print(f"  Last weekly buy  : {_fmt_ts(ps.last_weekly_buy_ts)}")
    print(f"  Last dip buy     : {_fmt_ts(ps.last_dip_24h_buy_ts)}")
    print(f"  Last drawdown    : {_fmt_ts(ps.last_dd_buy_ts)}")
    print(bar)

    log_path = Path(args.log)
    if log_path.exists():
        rows = _read_log(log_path)
        if rows:
            print(f"\n  Riwayat aksi terakhir (max 10) di {log_path}:")
            for r in rows[-10:]:
                print(
                    f"  {r['ts_utc']:<25} {r['reason']:<22} "
                    f"@ ${float(r['price']):>8.2f} "
                    f"-> {float(r['eth_out']):.6f} ETH "
                    f"(USDC ${float(r['usdc_balance']):>8.2f})"
                )
            total_eth = sum(float(r["eth_out"]) for r in rows)
            total_usd = sum(float(r["usd_in"]) for r in rows)
            avg = total_usd / total_eth if total_eth > 0 else 0.0
            print(f"\n  Total: {total_eth:.6f} ETH (modal terpakai ${total_usd:,.2f}, avg ${avg:.2f}/ETH)")
        else:
            print(f"\n  (log {log_path} kosong)")
    else:
        print(f"\n  (log {log_path} belum ada)")


def _fmt_ts(ts: Optional[int]) -> str:
    if ts is None:
        return "—"
    from datetime import datetime, timezone
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")


def _read_log(path: Path) -> List[dict]:
    with path.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _cmd_reset(args: argparse.Namespace) -> None:
    if not args.yes:
        print("Tidak menghapus apa pun. Pakai --yes untuk konfirmasi.")
        return
    p = Path(args.state)
    if p.exists():
        p.unlink()
        print(f"State file dihapus: {p}")
    else:
        print(f"State file tidak ada: {p}")


def main() -> None:
    args = parse_args()
    _setup_logging(args.debug)
    if args.cmd == "run":
        try:
            asyncio.run(_cmd_run(args))
        except KeyboardInterrupt:
            print("\n[paper] Dihentikan (Ctrl+C).")
            sys.exit(0)
    elif args.cmd == "tick":
        asyncio.run(_cmd_tick(args))
    elif args.cmd == "status":
        _cmd_status(args)
    elif args.cmd == "reset":
        _cmd_reset(args)


if __name__ == "__main__":
    main()
