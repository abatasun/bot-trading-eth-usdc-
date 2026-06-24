"""CLI untuk swing-accumulator: backtest, paper, live, walk-forward, MC.

Subcommand
----------

- ``backtest``      : simulasi historis pada candle 1H + 4H. Metrik utama
                       berupa pertumbuhan jumlah ETH (eth_growth_pct).

- ``paper``         : loop async paper-trading, persist state ke JSON.

- ``live``          : loop async live-trading via Uniswap V3. WAJIB
                       PRIVATE_KEY + RPC dengan saldo cukup.

- ``tick``          : 1 tick saja (paper atau live), cocok untuk cron.

- ``status``        : tampilkan ringkasan state file & log CSV terakhir.

- ``reset``         : hapus state file (perlu --yes).

- ``walk-forward``  : split data jadi N fold; tiap fold = window
                       in-sample (untuk param yg sama) + out-of-sample
                       (verifikasi). Mendeteksi degradasi metrik OOS yang
                       indikasi overfitting.

- ``monte-carlo``   : ambil journal trade backtest, acak urutannya N×,
                       laporkan distribusi ETH growth & max-drawdown.
                       Kalau strategi rapuh, urutan acak akan
                       mengungkap potensi loss yang lebih besar.

- ``optimize``      : grid-search sederhana atas beberapa parameter
                       penting (RSI threshold, tranche pct, dist EMA);
                       laporkan top-K kombinasi berdasarkan ETH growth.

Contoh
------

    # Backtest dengan modal 0.5 ETH + 2000 USDC
    python -m src.accumulator_swing_cli backtest --eth 0.5 --usdc 2000 --limit 2000

    # Paper trading (start: 0 ETH + 6300 USDC, tick tiap jam)
    python -m src.accumulator_swing_cli paper run --usdc 6300

    # Cron-style: 1 tick lalu exit
    python -m src.accumulator_swing_cli paper tick

    # Walk-forward: 5 fold
    python -m src.accumulator_swing_cli walk-forward --folds 5 --limit 2000

    # Monte Carlo: 1000 shuffle
    python -m src.accumulator_swing_cli monte-carlo --runs 1000 --limit 2000

    # Optimize sederhana
    python -m src.accumulator_swing_cli optimize --limit 2000
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import logging
import random
import statistics
import sys
from dataclasses import replace
from itertools import product
from pathlib import Path
from typing import List, Optional, Tuple

import aiohttp

from src.accumulator_swing.backtest import (
    SwingBacktestResult,
    SwingTrade,
    run_backtest,
)
from src.accumulator_swing.policy import SwingPolicyConfig
from src.accumulator_swing.runner import (
    SwingRunnerOptions,
    _tick as _runner_tick,
    run_loop,
)
from src.accumulator_swing.state_store import (
    StoredSwingState,
    SwingPaperPortfolio,
    load_state,
    save_state,
)
from src.backtest.costs import CostModel
from src.config import load_settings
from src.data.ohlcv import OHLCVClient
from src.execution.web3_client import Web3Stack
from src.models import Candle


DEFAULT_STATE = Path("./logs/swing_state.json")
DEFAULT_LOG = Path("./logs/swing_paper.csv")


# ─────────────────────────────────────────────────────────────────────
# Argument parsing helpers
# ─────────────────────────────────────────────────────────────────────


def _add_policy_overrides(p: argparse.ArgumentParser) -> None:
    """Tambah argumen optional untuk override parameter policy.

    Default = None artinya pakai nilai dari Settings (.env / config.py).
    """
    g = p.add_argument_group("policy override (optional)")
    g.add_argument("--sell-rsi", type=float, help="RSI minimum untuk sell")
    g.add_argument("--sell-dist-ema", type=float, help="Jarak %% dari EMA50 untuk sell")
    g.add_argument("--sell-tranche-pct", type=float, help="0..1 fraksi ETH/sell")
    g.add_argument("--sell-cooldown-h", type=float, help="Jam cooldown antar sell")

    g.add_argument("--buy-rsi", type=float, help="RSI maximum untuk buy")
    g.add_argument("--buy-dist-ema", type=float, help="Jarak %% di bawah EMA50 untuk buy")
    g.add_argument("--buy-tranche-pct", type=float, help="0..1 fraksi USDC/buy")
    g.add_argument("--buy-cooldown-h", type=float, help="Jam cooldown antar buy")
    g.add_argument("--buy-skip-rejection", action="store_true",
                   help="Lewati syarat candle rejection (lebih sering trigger)")
    g.add_argument("--buy-atr-min", type=float, help="ATR spike minimum untuk buy (default 1.5x)")
    g.add_argument("--buy-atr-max", type=float, help="ATR spike maksimum untuk buy (default 3.5x)")
    g.add_argument("--buy-vol-recovery", type=float, help="Volume recovery min untuk buy (default 1.2x)")

    g.add_argument("--shallow-rsi", type=float, help="RSI maximum shallow buy (default 42)")
    g.add_argument("--shallow-dist-ema", type=float, help="Jarak %% di bawah EMA50 shallow (default -1.0)")
    g.add_argument("--shallow-tranche-pct", type=float, help="0..1 fraksi USDC/shallow buy")
    g.add_argument("--shallow-cooldown-h", type=float, help="Jam cooldown antar shallow buy")

    g.add_argument("--max-trades-day", type=int, help="Max trades per hari")
    g.add_argument("--bearish-block", action="store_true",
                   help="Blokir buy total saat regime bearish")


def _apply_overrides(cfg: SwingPolicyConfig, args: argparse.Namespace) -> SwingPolicyConfig:
    """Return SwingPolicyConfig baru dengan override dari CLI."""
    updates = {}
    if getattr(args, "sell_rsi", None) is not None:
        updates["sell_rsi_min"] = args.sell_rsi
    if getattr(args, "sell_dist_ema", None) is not None:
        updates["sell_dist_ema_pct"] = args.sell_dist_ema
    if getattr(args, "sell_tranche_pct", None) is not None:
        updates["sell_tranche_pct"] = args.sell_tranche_pct
    if getattr(args, "sell_cooldown_h", None) is not None:
        updates["sell_cooldown_hours"] = args.sell_cooldown_h
    if getattr(args, "buy_rsi", None) is not None:
        updates["buy_rsi_max"] = args.buy_rsi
    if getattr(args, "buy_dist_ema", None) is not None:
        updates["buy_dist_ema_pct"] = args.buy_dist_ema
    if getattr(args, "buy_tranche_pct", None) is not None:
        updates["buy_tranche_pct"] = args.buy_tranche_pct
    if getattr(args, "buy_cooldown_h", None) is not None:
        updates["buy_cooldown_hours"] = args.buy_cooldown_h
    if getattr(args, "buy_skip_rejection", False):
        updates["buy_require_rejection"] = False
    if getattr(args, "buy_atr_min", None) is not None:
        updates["buy_atr_spike_min"] = args.buy_atr_min
    if getattr(args, "buy_atr_max", None) is not None:
        updates["buy_atr_spike_max"] = args.buy_atr_max
    if getattr(args, "buy_vol_recovery", None) is not None:
        updates["buy_volume_recovery"] = args.buy_vol_recovery
    if getattr(args, "shallow_rsi", None) is not None:
        updates["shallow_rsi_max"] = args.shallow_rsi
    if getattr(args, "shallow_dist_ema", None) is not None:
        updates["shallow_dist_ema_pct"] = args.shallow_dist_ema
    if getattr(args, "shallow_tranche_pct", None) is not None:
        updates["shallow_tranche_pct"] = args.shallow_tranche_pct
    if getattr(args, "shallow_cooldown_h", None) is not None:
        updates["shallow_cooldown_hours"] = args.shallow_cooldown_h
    if getattr(args, "max_trades_day", None) is not None:
        updates["max_trades_per_day"] = args.max_trades_day
    if getattr(args, "bearish_block", False):
        updates["bearish_block_buy"] = True
    return replace(cfg, **updates)


def _setup_logging(debug: bool = False) -> None:
    level = logging.DEBUG if debug else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


# ─────────────────────────────────────────────────────────────────────
# Subcommand: backtest
# ─────────────────────────────────────────────────────────────────────


async def _fetch_candles(
    limit: int,
    data_1h: str | None = None,
    data_4h: str | None = None,
) -> Tuple[List[Candle], List[Candle]]:
    """Ambil 1H + 4H candle.

    Jika ``data_1h`` & ``data_4h`` (path CSV) di-set, baca dari file lokal —
    bypass API. Kolom CSV: ts,open,high,low,close,volume (ts unix seconds).
    """
    if data_1h or data_4h:
        if not (data_1h and data_4h):
            raise ValueError("--data-1h dan --data-4h harus di-set bersamaan")
        c1 = _load_candles_csv(data_1h, limit=limit, tail=True)
        c4 = _load_candles_csv(data_4h, limit=max(220, limit // 4), tail=True)
        return c1, c4

    settings = load_settings()
    async with aiohttp.ClientSession() as session:
        client = OHLCVClient(
            session,
            settings.pool_address,
            settings.ohlcv_provider,
            settings.dexscreener_pair_url,
        )
        c1 = await client.get("1h", limit=limit)
        c4 = await client.get("4h", limit=max(220, limit // 4))
    return c1, c4


def _load_candles_csv(path: str, limit: int, tail: bool = True) -> List[Candle]:
    """Load candle dari CSV. Format: ts,open,high,low,close,volume."""
    import csv as _csv
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Data file tidak ditemukan: {path}")
    rows: List[Candle] = []
    with p.open("r", encoding="utf-8") as f:
        reader = _csv.DictReader(f)
        for r in reader:
            try:
                rows.append(Candle(
                    ts=int(float(r["ts"])),
                    open=float(r["open"]),
                    high=float(r["high"]),
                    low=float(r["low"]),
                    close=float(r["close"]),
                    volume=float(r["volume"]),
                ))
            except (KeyError, ValueError):
                continue
    rows.sort(key=lambda c: c.ts)
    # Dedupe by ts (jaga-jaga)
    seen = set()
    deduped: List[Candle] = []
    for c in rows:
        if c.ts in seen:
            continue
        seen.add(c.ts)
        deduped.append(c)
    if limit > 0 and len(deduped) > limit:
        if tail:
            deduped = deduped[-limit:]
        else:
            deduped = deduped[:limit]
    return deduped


async def _cmd_backtest(args: argparse.Namespace) -> None:
    settings = load_settings()
    cfg = _apply_overrides(SwingPolicyConfig.from_settings(settings), args)
    costs = CostModel.from_settings(settings)

    print(f"\nMengambil {args.limit} candle 1H + 4H...")
    c1, c4 = await _fetch_candles(args.limit, getattr(args, 'data_1h', None), getattr(args, 'data_4h', None))
    if not c1:
        print("Tidak ada data.")
        return
    print(f"Data: {len(c1)} bar 1H ({c1[0].close:.0f} -> {c1[-1].close:.0f}, "
          f"{(c1[-1].close/c1[0].close-1)*100:+.1f}%)\n")
    print(f"Cost per swap: {costs.total_swap_cost_pct*100:.4f}% + ${costs.gas_usd_per_swap}/swap\n")

    res = run_backtest(
        settings, c1, c4,
        initial_eth=args.eth,
        initial_usdc=args.usdc,
        cfg=cfg,
        cost_model=costs,
    )
    print(res.summary())

    # Top blocked reasons (debug filter mana yang paling sering nge-block)
    if args.debug and res.blocked_reasons_count:
        top = sorted(res.blocked_reasons_count.items(), key=lambda kv: -kv[1])[:10]
        print("\n  Top alasan HOLD:")
        for r, n in top:
            print(f"  - {n:>4}× {r[:60]}")


# ─────────────────────────────────────────────────────────────────────
# Subcommand: paper / live (run | tick)
# ─────────────────────────────────────────────────────────────────────


def _build_runner_opts(args: argparse.Namespace, mode: str) -> SwingRunnerOptions:
    return SwingRunnerOptions(
        state_path=Path(args.state),
        log_path=Path(args.log),
        poll_seconds=getattr(args, "poll_seconds", 3600.0),
        candle_limit=getattr(args, "candle_limit", 2000),
        mode=mode,
        start_eth=getattr(args, "eth", 0.0),
        start_usdc=getattr(args, "usdc", 6300.0),
    )


async def _cmd_paper_run(args: argparse.Namespace) -> None:
    settings = load_settings()
    cfg = _apply_overrides(SwingPolicyConfig.from_settings(settings), args)
    opts = _build_runner_opts(args, "paper")
    print(f"[paper] State: {opts.state_path}")
    print(f"[paper] Log : {opts.log_path}")
    print(f"[paper] Modal awal (init only): {opts.start_eth:.4f} ETH + ${opts.start_usdc:,.0f}")
    print(f"[paper] Tick tiap {opts.poll_seconds}s. Ctrl+C untuk berhenti.")
    await run_loop(settings, cfg, opts)


async def _cmd_paper_tick(args: argparse.Namespace) -> None:
    settings = load_settings()
    cfg = _apply_overrides(SwingPolicyConfig.from_settings(settings), args)
    opts = _build_runner_opts(args, "paper")
    state = load_state(opts.state_path) or StoredSwingState(mode="paper")
    costs = CostModel.from_settings(settings)
    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        await _runner_tick(session, settings, cfg, state, costs, opts)


async def _cmd_live_run(args: argparse.Namespace) -> None:
    settings = load_settings()
    cfg = _apply_overrides(SwingPolicyConfig.from_settings(settings), args)
    opts = _build_runner_opts(args, "live")
    print(f"[LIVE] State: {opts.state_path}")
    print(f"[LIVE] Log : {opts.log_path}")
    print(f"[LIVE] Tick tiap {opts.poll_seconds}s. Ctrl+C untuk berhenti.")
    print(f"[LIVE] PERHATIAN: ini akan mengirim transaksi sungguhan ke Base mainnet.")
    if not args.yes:
        ans = input("[LIVE] Lanjut? ketik 'i agree' untuk konfirmasi: ").strip().lower()
        if ans != "i agree":
            print("Dibatalkan.")
            return
    await run_loop(settings, cfg, opts)


async def _cmd_live_tick(args: argparse.Namespace) -> None:
    settings = load_settings()
    cfg = _apply_overrides(SwingPolicyConfig.from_settings(settings), args)
    opts = _build_runner_opts(args, "live")
    state = load_state(opts.state_path) or StoredSwingState(mode="live")
    costs = CostModel.from_settings(settings)
    web3_stack = Web3Stack(settings)
    if not web3_stack.account:
        print("LIVE tick: PRIVATE_KEY belum di-set di .env")
        return
    if not await web3_stack.chain_ok():
        print("LIVE tick: RPC chain id bukan Base (8453)")
        return
    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        await _runner_tick(session, settings, cfg, state, costs, opts, web3_stack)


# ─────────────────────────────────────────────────────────────────────
# Subcommand: status / reset
# ─────────────────────────────────────────────────────────────────────


def _cmd_status(args: argparse.Namespace) -> None:
    state = load_state(Path(args.state))
    if state is None:
        print(f"State file '{args.state}' tidak ada / belum dibuat.")
        return
    bar = "=" * 64
    print(bar)
    print(f"  SWING ACCUMULATOR STATE   ({args.state})")
    print(bar)
    print(f"  Mode             : {state.mode}")
    print(f"  Updated at (UTC) : {state.updated_at or 'unknown'}")
    if state.paper_portfolio:
        pp = state.paper_portfolio
        print(f"  Modal awal       : {pp.start_eth:.6f} ETH + ${pp.start_usdc:,.2f}")
        print(f"  Saldo ETH        : {pp.eth:.6f}")
        print(f"  Saldo USDC       : ${pp.usdc:,.2f}")
    ps = state.policy_state
    print(f"  Last sell        : {_fmt_ts(ps.last_sell_ts)}")
    print(f"  Last buy         : {_fmt_ts(ps.last_buy_ts)}")
    print(f"  Sell tranches    : {ps.sell_tranches_used}")
    print(f"  Buy tranches     : {ps.buy_tranches_used}")
    print(f"  Equity peak USD  : ${ps.equity_peak_usd:,.2f}")
    print(f"  Emergency stop   : {'YES — ' + ps.emergency_reason if ps.emergency_stopped else 'no'}")
    print(f"  Trades hari ini  : {ps.trades_today(int(__import__('time').time()))}")
    print(bar)

    log_path = Path(args.log)
    if log_path.exists():
        rows = _read_log(log_path)
        if rows:
            print(f"\n  Riwayat aksi terakhir (max 15) di {log_path}:")
            for r in rows[-15:]:
                action = r.get("action", "")
                print(
                    f"  {r['ts_utc']:<25} {action:<5} "
                    f"@ ${float(r['price']):>8.2f} "
                    f"ETH={float(r['eth_balance']):>10.6f} "
                    f"USDC=${float(r['usdc_balance']):>9.2f} "
                    f"{r.get('reason', '')[:40]}"
                )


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


# ─────────────────────────────────────────────────────────────────────
# Subcommand: walk-forward
# ─────────────────────────────────────────────────────────────────────


async def _cmd_walk_forward(args: argparse.Namespace) -> None:
    settings = load_settings()
    cfg = _apply_overrides(SwingPolicyConfig.from_settings(settings), args)
    costs = CostModel.from_settings(settings)

    print(f"\nMengambil {args.limit} candle 1H + 4H...")
    c1, c4 = await _fetch_candles(args.limit, getattr(args, 'data_1h', None), getattr(args, 'data_4h', None))
    if not c1 or len(c1) < 400:
        print("Data tidak cukup (perlu >= 400 bar).")
        return

    n = max(2, args.folds)
    fold_size = len(c1) // n
    print(f"Walk-forward: {n} fold @ ~{fold_size} bar/fold\n")
    print(f"  {'Fold':<6}{'Bars':>6}{'B&H%':>9}{'ETH end':>12}{'Growth%':>10}{'Trips':>7}{'WR%':>7}{'PF':>7}{'MaxDD%':>9}")
    print("  " + "-" * 76)

    growths: List[float] = []
    pfs: List[float] = []
    rt_total = 0
    for i in range(n):
        a = i * fold_size
        b = (i + 1) * fold_size if i < n - 1 else len(c1)
        win_1h = c1[a:b]
        ts_lo, ts_hi = win_1h[0].ts, win_1h[-1].ts
        win_4h = [c for c in c4 if ts_lo <= c.ts <= ts_hi]
        if len(win_1h) < 250:
            continue
        bh = (win_1h[-1].close / win_1h[0].close - 1) * 100
        res = run_backtest(
            settings, win_1h, win_4h,
            initial_eth=args.eth, initial_usdc=args.usdc,
            cfg=cfg, cost_model=costs,
        )
        growths.append(res.eth_growth_pct)
        if res.profit_factor != float("inf"):
            pfs.append(res.profit_factor)
        rt_total += res.round_trips
        pf_str = "inf" if res.profit_factor == float("inf") else f"{res.profit_factor:.2f}"
        print(
            f"  {i+1:<6}{len(win_1h):>6}{bh:>+9.1f}{res.final_eth:>12.6f}"
            f"{res.eth_growth_pct:>+10.2f}{res.round_trips:>7}"
            f"{res.win_rate*100:>7.1f}{pf_str:>7}{res.max_drawdown_pct:>9.2f}"
        )

    if not growths:
        print("\nTidak ada fold valid.")
        return

    print()
    print(f"  Mean growth%      : {statistics.mean(growths):+.2f}")
    print(f"  Stdev growth%     : {statistics.pstdev(growths):.2f}")
    print(f"  Min/Max growth%   : {min(growths):+.2f} / {max(growths):+.2f}")
    print(f"  Folds positif     : {sum(1 for g in growths if g > 0)}/{len(growths)}")
    if pfs:
        print(f"  Mean profit factor: {statistics.mean(pfs):.2f}")
    print(f"  Total round-trips : {rt_total}")
    print()
    print("  Edge dianggap kuat jika: mayoritas fold positif, "
          "stdev rendah relatif terhadap mean.")


# ─────────────────────────────────────────────────────────────────────
# Subcommand: monte-carlo
# ─────────────────────────────────────────────────────────────────────


def _shuffle_simulate(
    journal: List[SwingTrade],
    initial_eth: float,
    initial_usdc: float,
    final_price: float,
) -> Tuple[float, float]:
    """Replay journal dengan urutan acak; return (eth_growth_pct, max_dd_pct).

    Tujuan: melihat berapa banyak hasil bergantung pada sequencing.
    Strategi yang robust akan menghasilkan distribusi terpusat. Strategi
    yang rapuh akan menunjukkan ekor kiri yang lebar (worst-case).
    """
    journal = list(journal)
    random.shuffle(journal)
    eth = initial_eth
    usdc = initial_usdc
    equity_curve = [eth * final_price + usdc]
    initial_eq = equity_curve[0]
    peak = initial_eq
    max_dd = 0.0
    for t in journal:
        eth += t.eth_delta
        usdc += t.usdc_delta - t.fee_usd  # fee sudah include gas
        if eth < 0 or usdc < 0:
            # Akibat reorder, urutan trade bisa membuat saldo negatif
            # sementara — skip perhitungan tapi tetap teruskan.
            continue
        eq = eth * t.price + usdc
        equity_curve.append(eq)
        peak = max(peak, eq)
        if peak > 0:
            dd = (peak - eq) / peak * 100
            if dd > max_dd:
                max_dd = dd
    eth_growth = (eth - initial_eth) / initial_eth * 100 if initial_eth > 0 else (
        (eth * final_price + usdc - initial_eq) / initial_eq * 100
    )
    return eth_growth, max_dd


async def _cmd_monte_carlo(args: argparse.Namespace) -> None:
    settings = load_settings()
    cfg = _apply_overrides(SwingPolicyConfig.from_settings(settings), args)
    costs = CostModel.from_settings(settings)

    print(f"\nMengambil {args.limit} candle 1H + 4H...")
    c1, c4 = await _fetch_candles(args.limit, getattr(args, 'data_1h', None), getattr(args, 'data_4h', None))

    res = run_backtest(
        settings, c1, c4,
        initial_eth=args.eth, initial_usdc=args.usdc,
        cfg=cfg, cost_model=costs,
    )
    if not res.trade_journal:
        print("Tidak ada trade pada backtest base — Monte Carlo skip.")
        return

    print(f"Base run: {res.trades} eksekusi, ETH growth {res.eth_growth_pct:+.2f}%")
    print(f"Monte Carlo: {args.runs} shuffle ...")

    growths: List[float] = []
    dds: List[float] = []
    final_price = float(c1[-1].close)
    for _ in range(args.runs):
        g, dd = _shuffle_simulate(res.trade_journal, args.eth, args.usdc, final_price)
        growths.append(g)
        dds.append(dd)

    growths_sorted = sorted(growths)
    dds_sorted = sorted(dds)
    n = len(growths)

    def pct(seq, p):
        return seq[int(n * p / 100)]

    print()
    print("  ETH growth % (distribusi shuffle)")
    print(f"   p5  / p25 / p50 / p75 / p95 = "
          f"{pct(growths_sorted, 5):+.2f} / "
          f"{pct(growths_sorted, 25):+.2f} / "
          f"{pct(growths_sorted, 50):+.2f} / "
          f"{pct(growths_sorted, 75):+.2f} / "
          f"{pct(growths_sorted, 95):+.2f}")
    print(f"   mean  : {statistics.mean(growths):+.2f}    "
          f"stdev : {statistics.pstdev(growths):.2f}")
    print()
    print("  Max drawdown % (distribusi shuffle)")
    print(f"   p5  / p50 / p95  = "
          f"{pct(dds_sorted, 5):.2f} / "
          f"{pct(dds_sorted, 50):.2f} / "
          f"{pct(dds_sorted, 95):.2f}")
    print()
    print("  Catatan: shuffle melanggar urutan kausal asli, jadi hasil ini")
    print("  hanyalah indikasi bagaimana sequencing memengaruhi outcome.")
    print("  Strategi robust = distribusi growth sempit & p5 masih > 0.")


# ─────────────────────────────────────────────────────────────────────
# Subcommand: optimize (grid-search ringan)
# ─────────────────────────────────────────────────────────────────────


async def _cmd_optimize(args: argparse.Namespace) -> None:
    settings = load_settings()
    base_cfg = _apply_overrides(SwingPolicyConfig.from_settings(settings), args)
    costs = CostModel.from_settings(settings)

    print(f"\nMengambil {args.limit} candle 1H + 4H...")
    c1, c4 = await _fetch_candles(args.limit, getattr(args, 'data_1h', None), getattr(args, 'data_4h', None))
    if not c1:
        print("Tidak ada data.")
        return

    # Grid yang reasonable. Angka kecil agar tidak overfit + cepat.
    sell_rsis = [70.0, 72.0, 75.0, 78.0]
    buy_rsis = [25.0, 28.0, 30.0, 33.0]
    sell_tranches = [0.20, 0.30, 0.40]
    buy_tranches = [0.25, 0.35, 0.45]

    total = len(sell_rsis) * len(buy_rsis) * len(sell_tranches) * len(buy_tranches)
    print(f"\nGrid: {total} kombinasi. Menjalankan backtest tiap kombinasi...")

    candidates = []
    done = 0
    last_log = 0
    for sr, br, st, bt in product(sell_rsis, buy_rsis, sell_tranches, buy_tranches):
        cfg = replace(
            base_cfg,
            sell_rsi_min=sr,
            buy_rsi_max=br,
            sell_tranche_pct=st,
            buy_tranche_pct=bt,
        )
        res = run_backtest(
            settings, c1, c4,
            initial_eth=args.eth, initial_usdc=args.usdc,
            cfg=cfg, cost_model=costs,
        )
        candidates.append((sr, br, st, bt, res))
        done += 1
        # Progress tiap ~10%
        if done - last_log >= max(1, total // 10):
            print(f"  ... {done}/{total} ({done*100//total}%)")
            last_log = done

    # Filter realistis: minimal 1 round-trip (kalau ketat 5, biasanya kosong di
    # data 90 hari karena strategi anti-overtrading by design).
    min_rt = max(1, args.min_trips)
    valid = [(sr, br, st, bt, r) for sr, br, st, bt, r in candidates
             if r.round_trips >= min_rt and (r.profit_factor >= 1.0 or r.profit_factor == float("inf"))]
    valid.sort(key=lambda x: -x[4].eth_growth_pct)

    print()
    print(f"  Top 15 berdasarkan ETH growth %  (filter: PF>=1.0, round-trips>={min_rt})")
    print(f"  {'sRSI':>5}{'bRSI':>5}{'sT%':>5}{'bT%':>5}"
          f"{'Trips':>7}{'Trades':>7}{'Growth%':>10}{'PF':>7}{'MaxDD%':>8}")
    print("  " + "-" * 64)
    for sr, br, st, bt, r in valid[:15]:
        pf = "inf" if r.profit_factor == float("inf") else f"{r.profit_factor:.2f}"
        print(
            f"  {sr:>5.0f}{br:>5.0f}{st*100:>5.0f}{bt*100:>5.0f}"
            f"{r.round_trips:>7}{r.trades:>7}{r.eth_growth_pct:>+10.2f}{pf:>7}{r.max_drawdown_pct:>8.2f}"
        )

    if not valid:
        # Tetap tampilkan top-5 walau gagal filter, supaya user tahu kondisi sample.
        print("  (tidak ada kombinasi lolos filter)")
        print()
        print("  Top 5 by ETH growth (TANPA filter — data sample mungkin terlalu pendek):")
        candidates.sort(key=lambda x: -x[4].eth_growth_pct)
        for sr, br, st, bt, r in candidates[:5]:
            pf = "inf" if r.profit_factor == float("inf") else f"{r.profit_factor:.2f}"
            print(
                f"  {sr:>5.0f}{br:>5.0f}{st*100:>5.0f}{bt*100:>5.0f}"
                f"{r.round_trips:>7}{r.trades:>7}{r.eth_growth_pct:>+10.2f}{pf:>7}{r.max_drawdown_pct:>8.2f}"
            )

    print(f"\n  Total valid: {len(valid)}/{len(candidates)} kombinasi")
    print("  Catatan: hasil optimize HARUS divalidasi dengan walk-forward sebelum dipakai live.")


# ─────────────────────────────────────────────────────────────────────
# Subcommand: compare-windows (ETH growth across non-overlapping windows)
# ─────────────────────────────────────────────────────────────────────


async def _cmd_compare_windows(args: argparse.Namespace) -> None:
    """Bandingkan performa swing-accumulator di N window pasar berbeda.

    Berbeda dengan ``walk-forward`` yang fokus ke validasi anti-overfit,
    command ini menyajikan **karakter window** (drift, B&H%) berdampingan
    dengan ETH growth strategi — cara cepat lihat di regime mana
    swing-accumulator menang (range/choppy) dan di mana kalah (one-way reli).
    """
    settings = load_settings()
    cfg = _apply_overrides(SwingPolicyConfig.from_settings(settings), args)
    costs = CostModel.from_settings(settings)

    print(f"\nMengambil {args.limit} candle 1H + 4H...")
    c1, c4 = await _fetch_candles(args.limit, getattr(args, 'data_1h', None), getattr(args, 'data_4h', None))
    if not c1 or len(c1) < 400:
        print("Data tidak cukup.")
        return

    n = max(2, args.windows)
    size = len(c1) // n
    print(f"\nCompare-windows: {n} window @ ~{size} bar/window  "
          f"({size//24} hari per window)\n")

    print(f"  {'Win':<5}{'Bars':>6}{'Drift%/h':>10}{'B&H%':>9}"
          f"{'Trips':>7}{'Final ETH':>11}{'Growth%':>10}"
          f"{'PF':>7}{'MaxDD%':>9}")
    print("  " + "-" * 80)

    aggregate_growth = []
    aggregate_trips = 0
    aggregate_pf = []

    for i in range(n):
        a = i * size
        b = (i + 1) * size if i < n - 1 else len(c1)
        win_1h = c1[a:b]
        ts_lo, ts_hi = win_1h[0].ts, win_1h[-1].ts
        win_4h = [c for c in c4 if ts_lo <= c.ts <= ts_hi]
        if len(win_1h) < 250:
            continue

        # Karakter window
        closes = [c.close for c in win_1h]
        rets = [(closes[k+1] - closes[k]) / closes[k] for k in range(len(closes) - 1)]
        drift = (sum(rets) / len(rets) * 100) if rets else 0.0
        bh = (closes[-1] / closes[0] - 1) * 100

        res = run_backtest(
            settings, win_1h, win_4h,
            initial_eth=args.eth, initial_usdc=args.usdc,
            cfg=cfg, cost_model=costs,
        )
        aggregate_growth.append(res.eth_growth_pct)
        aggregate_trips += res.round_trips
        if res.profit_factor not in (float("inf"), 0.0):
            aggregate_pf.append(res.profit_factor)

        pf_str = "inf" if res.profit_factor == float("inf") else f"{res.profit_factor:.2f}"
        print(
            f"  {i+1:<5}{len(win_1h):>6}{drift:>+10.4f}{bh:>+9.1f}"
            f"{res.round_trips:>7}{res.final_eth:>11.6f}"
            f"{res.eth_growth_pct:>+10.2f}{pf_str:>7}"
            f"{res.max_drawdown_pct:>9.2f}"
        )

    if not aggregate_growth:
        print("\nTidak ada window valid.")
        return

    print()
    pos_count = sum(1 for g in aggregate_growth if g > 0)
    print(f"  AGREGAT")
    print(f"  Window positif    : {pos_count}/{len(aggregate_growth)}")
    print(f"  Mean ETH growth   : {statistics.mean(aggregate_growth):+.2f}%")
    print(f"  Median ETH growth : {statistics.median(aggregate_growth):+.2f}%")
    print(f"  Min/Max           : {min(aggregate_growth):+.2f}% / {max(aggregate_growth):+.2f}%")
    print(f"  Total round-trips : {aggregate_trips}")
    if aggregate_pf:
        print(f"  Mean PF (valid)   : {statistics.mean(aggregate_pf):.2f}")
    print()
    print("  Strategi sehat: mayoritas window positif, growth konsisten,")
    print("  PF >= 1.3 di window dengan round-trip cukup.")


# ─────────────────────────────────────────────────────────────────────
# Subcommand: diagnose (deep dive: filter mana yang dominan blokir trade)
# ─────────────────────────────────────────────────────────────────────


async def _cmd_diagnose(args: argparse.Namespace) -> None:
    """Deep diagnostic: tally untuk setiap kondisi filter, berapa kali
    pass/fail di seluruh bar.

    Tujuan: tahu filter mana yang paling sering memblokir.
    Misalnya kalau "vol_spike >= threshold" hanya 5/2000 bar, mungkin
    threshold-nya terlalu tinggi untuk regime saat ini.
    """
    from src.indicators.technical import (
        atr,
        atr_spike_ratio,
        bollinger,
        distance_from_ma_pct,
        ema,
        is_bullish_rejection,
        rsi,
        volume_spike_ratio,
    )
    import numpy as np

    settings = load_settings()
    cfg = _apply_overrides(SwingPolicyConfig.from_settings(settings), args)

    print(f"\nMengambil {args.limit} candle 1H + 4H...")
    c1, c4 = await _fetch_candles(args.limit, getattr(args, 'data_1h', None), getattr(args, 'data_4h', None))
    if not c1:
        print("Tidak ada data.")
        return

    o = np.array([c.open for c in c1], dtype=float)
    h = np.array([c.high for c in c1], dtype=float)
    lo = np.array([c.low for c in c1], dtype=float)
    cl = np.array([c.close for c in c1], dtype=float)
    vol = np.array([c.volume for c in c1], dtype=float)

    e50 = ema(cl, cfg.ema_dev_ref)
    a = atr(h, lo, cl, 14)
    a_spike = atr_spike_ratio(a, period=20)
    bb_lo, bb_mid, bb_up = bollinger(cl, cfg.sell_bb_period, cfg.sell_bb_k)
    r = rsi(cl, cfg.rsi_period)
    v_spike = volume_spike_ratio(vol, 20)
    dist = distance_from_ma_pct(cl, e50)
    rej = is_bullish_rejection(o, h, lo, cl)

    n_total = 0
    sell = {"rsi": 0, "above_bb": 0, "volume": 0, "far_ema": 0, "not_panic": 0, "all": 0}
    buy = {"rsi": 0, "below_ema": 0, "atr_panic": 0, "volume_rec": 0, "rejection": 0, "not_parabolic": 0, "all": 0}
    shallow = {"rsi": 0, "below_ema": 0, "volume": 0, "all": 0}

    warmup = 220
    for i in range(warmup, len(c1)):
        if (np.isnan(r[i]) or np.isnan(bb_up[i]) or np.isnan(v_spike[i])
                or np.isnan(dist[i]) or np.isnan(e50[i]) or np.isnan(a_spike[i])):
            continue
        n_total += 1

        rsi_v = float(r[i])
        bb_u = float(bb_up[i])
        vs = float(v_spike[i])
        de = float(dist[i])
        asv = float(a_spike[i])

        if rsi_v >= cfg.sell_rsi_min:
            sell["rsi"] += 1
        if cl[i] > bb_u:
            sell["above_bb"] += 1
        if vs >= cfg.sell_volume_spike:
            sell["volume"] += 1
        if de >= cfg.sell_dist_ema_pct:
            sell["far_ema"] += 1
        if asv <= cfg.sell_block_atr_spike:
            sell["not_panic"] += 1
        if (rsi_v >= cfg.sell_rsi_min and cl[i] > bb_u and vs >= cfg.sell_volume_spike
                and de >= cfg.sell_dist_ema_pct and asv <= cfg.sell_block_atr_spike):
            sell["all"] += 1

        if rsi_v <= cfg.buy_rsi_max:
            buy["rsi"] += 1
        if de <= cfg.buy_dist_ema_pct:
            buy["below_ema"] += 1
        if cfg.buy_atr_spike_min <= asv <= cfg.buy_atr_spike_max:
            buy["atr_panic"] += 1
        if vs >= cfg.buy_volume_recovery:
            buy["volume_rec"] += 1
        if rej[i]:
            buy["rejection"] += 1
        if de < cfg.buy_block_above_ema_pct:
            buy["not_parabolic"] += 1
        if (rsi_v <= cfg.buy_rsi_max and de <= cfg.buy_dist_ema_pct
                and cfg.buy_atr_spike_min <= asv <= cfg.buy_atr_spike_max
                and vs >= cfg.buy_volume_recovery
                and (not cfg.buy_require_rejection or rej[i])
                and de < cfg.buy_block_above_ema_pct):
            buy["all"] += 1

        if rsi_v <= cfg.shallow_rsi_max:
            shallow["rsi"] += 1
        if de <= cfg.shallow_dist_ema_pct:
            shallow["below_ema"] += 1
        if vs >= cfg.shallow_volume_min:
            shallow["volume"] += 1
        if (rsi_v <= cfg.shallow_rsi_max and de <= cfg.shallow_dist_ema_pct
                and vs >= cfg.shallow_volume_min):
            shallow["all"] += 1

    if n_total == 0:
        print("Tidak ada bar valid.")
        return

    def _pct(n: int) -> str:
        return f"{n}/{n_total} ({n/n_total*100:5.1f}%)"

    print(f"\n  Bar dianalisis: {n_total}")
    print()
    print(f"  SELL FILTERS (RSI>={cfg.sell_rsi_min:.0f}, vol>={cfg.sell_volume_spike}x, "
          f"dist>=+{cfg.sell_dist_ema_pct}%, atr<={cfg.sell_block_atr_spike}x)")
    print(f"    RSI overbought         : {_pct(sell['rsi'])}")
    print(f"    Close > Upper BB        : {_pct(sell['above_bb'])}")
    print(f"    Volume spike            : {_pct(sell['volume'])}")
    print(f"    Far from EMA50          : {_pct(sell['far_ema'])}")
    print(f"    Not panic (ATR ok)      : {_pct(sell['not_panic'])}")
    print(f"    *** ALL met (=trigger) : {_pct(sell['all'])}")
    print()
    print(f"  BUY DEEP PANIC FILTERS (RSI<={cfg.buy_rsi_max:.0f}, "
          f"dist<={cfg.buy_dist_ema_pct}%, ATR {cfg.buy_atr_spike_min}-{cfg.buy_atr_spike_max}x)")
    print(f"    RSI oversold            : {_pct(buy['rsi'])}")
    print(f"    Below EMA50             : {_pct(buy['below_ema'])}")
    print(f"    ATR panic (in range)    : {_pct(buy['atr_panic'])}")
    print(f"    Volume recovery         : {_pct(buy['volume_rec'])}")
    print(f"    Bullish rejection       : {_pct(buy['rejection'])}")
    print(f"    Not parabolic           : {_pct(buy['not_parabolic'])}")
    print(f"    *** ALL met (=trigger) : {_pct(buy['all'])}")
    print()
    print(f"  SHALLOW BUY FILTERS (RSI<={cfg.shallow_rsi_max:.0f}, "
          f"dist<={cfg.shallow_dist_ema_pct}%, vol>={cfg.shallow_volume_min}x)")
    print(f"    RSI <= shallow max      : {_pct(shallow['rsi'])}")
    print(f"    Below EMA50 (shallow)   : {_pct(shallow['below_ema'])}")
    print(f"    Volume >= shallow min   : {_pct(shallow['volume'])}")
    print(f"    *** ALL met (=trigger) : {_pct(shallow['all'])}")
    print()
    print("  Strategi anti-overtrading: ALL met biasanya kecil (<5% bar).")
    print("  Filter dengan % terendah = bottleneck — pertimbangkan loosen.")


# ─────────────────────────────────────────────────────────────────────
# Subcommand: plot (visualisasi backtest atau paper trading log)
# ─────────────────────────────────────────────────────────────────────


async def _cmd_plot(args: argparse.Namespace) -> None:
    """Plot equity curve, ETH balance, dan harga ETH untuk visualisasi.

    Source data:

    - ``--from backtest`` (default): jalankan backtest fresh, plot
      hasil. Cocok untuk lihat keputusan tiap bar di seluruh history.

    - ``--from paper``: pakai log CSV paper trading (``--log``).
      Plot equity riwayat trades aktual yang sudah terjadi.

    Output: PNG di ``--out`` (default ``logs/swing_plot.png``).
    """
    try:
        import matplotlib
        matplotlib.use("Agg")  # headless backend, tidak butuh GUI
        import matplotlib.pyplot as plt
        import matplotlib.dates as mdates
        from datetime import datetime, timezone
    except ImportError:
        print("matplotlib belum terinstall. Jalankan: pip install matplotlib")
        return

    settings = load_settings()
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if args.source == "backtest":
        cfg = _apply_overrides(SwingPolicyConfig.from_settings(settings), args)
        costs = CostModel.from_settings(settings)
        print(f"\nMengambil {args.limit} candle 1H + 4H...")
        c1, c4 = await _fetch_candles(args.limit, getattr(args, 'data_1h', None), getattr(args, 'data_4h', None))
        if not c1:
            print("Tidak ada data.")
            return

        res = run_backtest(
            settings, c1, c4,
            initial_eth=args.eth, initial_usdc=args.usdc,
            cfg=cfg, cost_model=costs,
        )
        print(f"Backtest: {res.trades} eksekusi, ETH growth {res.eth_growth_pct:+.2f}%")

        # X axis: timestamps untuk equity curve, ambil dari candles
        warmup = 220
        candles_used = c1[warmup:]
        # equity_curve panjang = bars_analyzed (= len(candles_used))
        n_eq = min(len(res.equity_curve), len(candles_used))
        xs = [datetime.fromtimestamp(candles_used[i].ts, tz=timezone.utc)
              for i in range(n_eq)]
        ys_equity = res.equity_curve[:n_eq]
        ys_price = [candles_used[i].close for i in range(n_eq)]

        # Trades untuk markers
        trade_xs = [datetime.fromtimestamp(t.ts, tz=timezone.utc) for t in res.trade_journal]
        sells = [(x, t.price) for x, t in zip(trade_xs, res.trade_journal) if t.action == "sell"]
        buys = [(x, t.price) for x, t in zip(trade_xs, res.trade_journal) if t.action == "buy"]

        # Hitung ETH balance over time (rebuild dari journal)
        eth_track = []
        eth = args.eth
        usdc = args.usdc
        trades_by_ts = {t.ts: t for t in res.trade_journal}
        for i in range(n_eq):
            ts = candles_used[i].ts
            if ts in trades_by_ts:
                t = trades_by_ts[ts]
                eth += t.eth_delta
                usdc += t.usdc_delta - t.fee_usd
            eth_track.append(eth)

        title_extra = f"backtest 1H {len(c1)}b"

    else:  # paper
        log_path = Path(args.log)
        if not log_path.exists():
            print(f"Log paper tidak ada: {log_path}")
            return
        rows = _read_log(log_path)
        if not rows:
            print("Log kosong, belum ada trade.")
            return

        xs = [datetime.fromisoformat(r["ts_utc"].replace("Z", "+00:00")) for r in rows]
        ys_equity = [float(r["equity_usd"]) for r in rows]
        ys_price = [float(r["price"]) for r in rows]
        eth_track = [float(r["eth_balance"]) for r in rows]
        sells = [(xs[i], float(r["price"])) for i, r in enumerate(rows) if r["action"] == "SELL"]
        buys = [(xs[i], float(r["price"])) for i, r in enumerate(rows) if r["action"] == "BUY"]
        title_extra = f"paper log ({len(rows)} entries)"

    if not xs:
        print("Tidak ada data untuk di-plot.")
        return

    # 3-panel figure
    fig, (ax_price, ax_eq, ax_eth) = plt.subplots(
        3, 1, figsize=(12, 9), sharex=True, gridspec_kw={"hspace": 0.18}
    )

    # ── Panel 1: Harga ETH dengan markers SELL/BUY ──
    ax_price.plot(xs, ys_price, color="#1f77b4", linewidth=1.2, label="ETH/USD")
    if sells:
        sx, sy = zip(*sells)
        ax_price.scatter(sx, sy, marker="v", color="#d62728", s=80,
                         edgecolors="white", linewidth=1.0, zorder=5, label="SELL")
    if buys:
        bx, by = zip(*buys)
        ax_price.scatter(bx, by, marker="^", color="#2ca02c", s=80,
                         edgecolors="white", linewidth=1.0, zorder=5, label="BUY")
    ax_price.set_ylabel("ETH price (USD)")
    ax_price.set_title(f"Swing Accumulator — {title_extra}")
    ax_price.legend(loc="upper left", fontsize=8)
    ax_price.grid(True, alpha=0.3)

    # ── Panel 2: Equity USD ──
    ax_eq.plot(xs, ys_equity, color="#ff7f0e", linewidth=1.2)
    ax_eq.fill_between(xs, ys_equity, min(ys_equity), color="#ff7f0e", alpha=0.1)
    if ys_equity:
        peak = max(ys_equity)
        trough = min(ys_equity[ys_equity.index(peak):]) if ys_equity else peak
        dd = (peak - trough) / peak * 100 if peak else 0
        ax_eq.axhline(peak, color="green", linestyle="--", alpha=0.4,
                      label=f"Peak: ${peak:,.0f}")
        ax_eq.axhline(trough, color="red", linestyle="--", alpha=0.4,
                      label=f"Trough: ${trough:,.0f} (DD {dd:.1f}%)")
    ax_eq.set_ylabel("Equity (USD)")
    ax_eq.legend(loc="upper left", fontsize=8)
    ax_eq.grid(True, alpha=0.3)

    # ── Panel 3: ETH balance over time ──
    ax_eth.plot(xs, eth_track, color="#2ca02c", linewidth=1.5)
    ax_eth.fill_between(xs, eth_track, min(eth_track), color="#2ca02c", alpha=0.1)
    if eth_track:
        ax_eth.axhline(eth_track[0], color="gray", linestyle=":", alpha=0.6,
                       label=f"Initial: {eth_track[0]:.4f} ETH")
        final_eth = eth_track[-1]
        growth = (final_eth - eth_track[0]) / eth_track[0] * 100 if eth_track[0] > 0 else 0
        ax_eth.axhline(final_eth, color="purple", linestyle="--", alpha=0.6,
                       label=f"Final: {final_eth:.4f} ETH ({growth:+.1f}%)")
    ax_eth.set_ylabel("ETH balance")
    ax_eth.set_xlabel("Date (UTC)")
    ax_eth.legend(loc="upper left", fontsize=8)
    ax_eth.grid(True, alpha=0.3)

    # X axis formatting
    ax_eth.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
    ax_eth.xaxis.set_major_locator(mdates.AutoDateLocator())
    fig.autofmt_xdate(rotation=30, ha="right")

    plt.tight_layout()
    plt.savefig(out_path, dpi=120, bbox_inches="tight")
    plt.close(fig)
    print(f"\nPlot tersimpan: {out_path}")
    print(f"  Panel 1: harga ETH dengan marker SELL/BUY")
    print(f"  Panel 2: equity USD curve dengan peak/trough")
    print(f"  Panel 3: ETH balance accumulation over time")


# ─────────────────────────────────────────────────────────────────────
# Argparse top-level
# ─────────────────────────────────────────────────────────────────────


def _add_common_paths(p: argparse.ArgumentParser) -> None:
    p.add_argument("--state", default=str(DEFAULT_STATE), help="Path state JSON")
    p.add_argument("--log", default=str(DEFAULT_LOG), help="Path log CSV")
    p.add_argument("--debug", action="store_true")


def _add_data_source(p: argparse.ArgumentParser) -> None:
    """Optional: pakai CSV lokal sebagai sumber candle (bypass API)."""
    g = p.add_argument_group("data source (optional, override API)")
    g.add_argument("--data-1h", help="Path CSV 1H candle (kolom: ts,open,high,low,close,volume)")
    g.add_argument("--data-4h", help="Path CSV 4H candle (kolom sama)")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Swing accumulator: ETH stacking via rebalance")
    _add_common_paths(p)
    sub = p.add_subparsers(dest="cmd", required=True)

    # backtest
    s = sub.add_parser("backtest", help="Simulasi historis")
    s.add_argument("--eth", type=float, default=0.0, help="Modal awal ETH")
    s.add_argument("--usdc", type=float, default=2000.0, help="Modal awal USDC")
    s.add_argument("--limit", type=int, default=2000)
    _add_policy_overrides(s)
    _add_data_source(s)

    # paper
    s_paper = sub.add_parser("paper", help="Paper trading runner")
    psub = s_paper.add_subparsers(dest="paper_cmd", required=True)

    s_paper_run = psub.add_parser("run", help="Loop terus")
    s_paper_run.add_argument("--eth", type=float, default=0.0)
    s_paper_run.add_argument("--usdc", type=float, default=6300.0)
    s_paper_run.add_argument("--poll-seconds", type=float, default=3600.0)
    s_paper_run.add_argument("--candle-limit", type=int, default=2000)
    _add_policy_overrides(s_paper_run)

    s_paper_tick = psub.add_parser("tick", help="1 tick lalu exit")
    s_paper_tick.add_argument("--eth", type=float, default=0.0)
    s_paper_tick.add_argument("--usdc", type=float, default=6300.0)
    s_paper_tick.add_argument("--candle-limit", type=int, default=2000)
    s_paper_tick.add_argument("--poll-seconds", type=float, default=3600.0)
    _add_policy_overrides(s_paper_tick)

    # live
    s_live = sub.add_parser("live", help="Live trading via Uniswap V3 (HATI-HATI)")
    lsub = s_live.add_subparsers(dest="live_cmd", required=True)

    s_live_run = lsub.add_parser("run", help="Loop terus")
    s_live_run.add_argument("--poll-seconds", type=float, default=3600.0)
    s_live_run.add_argument("--candle-limit", type=int, default=2000)
    s_live_run.add_argument("--yes", action="store_true",
                            help="Skip prompt konfirmasi (gunakan dengan hati-hati)")
    _add_policy_overrides(s_live_run)

    s_live_tick = lsub.add_parser("tick", help="1 tick live lalu exit")
    s_live_tick.add_argument("--candle-limit", type=int, default=2000)
    s_live_tick.add_argument("--poll-seconds", type=float, default=3600.0)
    _add_policy_overrides(s_live_tick)

    # status
    sub.add_parser("status", help="Tampilkan ringkasan state & log")

    # reset
    s_reset = sub.add_parser("reset", help="Hapus state file")
    s_reset.add_argument("--yes", action="store_true", help="Konfirmasi penghapusan")

    # walk-forward
    s_wf = sub.add_parser("walk-forward", help="Validasi anti-overfit")
    s_wf.add_argument("--folds", type=int, default=5)
    s_wf.add_argument("--limit", type=int, default=2000)
    s_wf.add_argument("--eth", type=float, default=0.0)
    s_wf.add_argument("--usdc", type=float, default=2000.0)
    _add_policy_overrides(s_wf)
    _add_data_source(s_wf)

    # monte-carlo
    s_mc = sub.add_parser("monte-carlo", help="Distribusi hasil dari shuffle journal")
    s_mc.add_argument("--runs", type=int, default=1000)
    s_mc.add_argument("--limit", type=int, default=2000)
    s_mc.add_argument("--eth", type=float, default=0.0)
    s_mc.add_argument("--usdc", type=float, default=2000.0)
    _add_policy_overrides(s_mc)
    _add_data_source(s_mc)

    # optimize
    s_opt = sub.add_parser("optimize", help="Grid-search ringan parameter penting")
    s_opt.add_argument("--limit", type=int, default=2000)
    s_opt.add_argument("--eth", type=float, default=0.0)
    s_opt.add_argument("--usdc", type=float, default=2000.0)
    s_opt.add_argument("--min-trips", type=int, default=1,
                       help="Min round-trips untuk lolos filter (default 1, untuk data >180 hari pakai 5)")
    _add_policy_overrides(s_opt)
    _add_data_source(s_opt)

    # compare-windows
    s_cw = sub.add_parser("compare-windows", help="Bandingkan ETH growth di N window berbeda")
    s_cw.add_argument("--windows", type=int, default=4)
    s_cw.add_argument("--limit", type=int, default=2000)
    s_cw.add_argument("--eth", type=float, default=0.5)
    s_cw.add_argument("--usdc", type=float, default=2000.0)
    _add_policy_overrides(s_cw)
    _add_data_source(s_cw)

    # diagnose
    s_diag = sub.add_parser("diagnose", help="Tally per filter — lihat mana yang dominan blokir")
    s_diag.add_argument("--limit", type=int, default=2000)
    _add_policy_overrides(s_diag)
    _add_data_source(s_diag)

    # plot
    s_plot = sub.add_parser("plot", help="Plot equity curve, ETH balance, harga ETH")
    s_plot.add_argument("--source", choices=["backtest", "paper"], default="backtest",
                        help="Sumber data: 'backtest' (run fresh) atau 'paper' (log CSV)")
    s_plot.add_argument("--out", default="logs/swing_plot.png", help="Path output PNG")
    s_plot.add_argument("--limit", type=int, default=2000, help="Candle limit (untuk backtest)")
    s_plot.add_argument("--eth", type=float, default=0.5, help="Modal awal ETH (untuk backtest)")
    s_plot.add_argument("--usdc", type=float, default=2000.0, help="Modal awal USDC (untuk backtest)")
    _add_policy_overrides(s_plot)

    return p.parse_args()


def main() -> None:
    args = parse_args()
    _setup_logging(getattr(args, "debug", False))

    cmd = args.cmd
    try:
        if cmd == "backtest":
            asyncio.run(_cmd_backtest(args))
        elif cmd == "paper":
            if args.paper_cmd == "run":
                asyncio.run(_cmd_paper_run(args))
            else:
                asyncio.run(_cmd_paper_tick(args))
        elif cmd == "live":
            if args.live_cmd == "run":
                asyncio.run(_cmd_live_run(args))
            else:
                asyncio.run(_cmd_live_tick(args))
        elif cmd == "status":
            _cmd_status(args)
        elif cmd == "reset":
            _cmd_reset(args)
        elif cmd == "walk-forward":
            asyncio.run(_cmd_walk_forward(args))
        elif cmd == "monte-carlo":
            asyncio.run(_cmd_monte_carlo(args))
        elif cmd == "optimize":
            asyncio.run(_cmd_optimize(args))
        elif cmd == "compare-windows":
            asyncio.run(_cmd_compare_windows(args))
        elif cmd == "diagnose":
            asyncio.run(_cmd_diagnose(args))
        elif cmd == "plot":
            asyncio.run(_cmd_plot(args))
    except KeyboardInterrupt:
        print("\nDihentikan (Ctrl+C).")
        sys.exit(0)


if __name__ == "__main__":
    main()
