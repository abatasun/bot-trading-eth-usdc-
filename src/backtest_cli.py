"""Backtest CLI dengan biaya realistis dan walk-forward split.

Dua mode utama:

1. ``--mode full`` (default): backtest seluruh data dengan biaya realistis.
   Output = metrik lengkap (profit factor, expectancy, max DD, Sharpe proxy)
   plus rincian biaya yang dipakai supaya tidak ada angka tersembunyi.

2. ``--mode walkforward``: split data jadi IN-SAMPLE (default 70%) dan
   OUT-OF-SAMPLE (30%). Bandingkan metrik kedua segmen. Kalau OOS jauh
   lebih jelek, itu sinyal kuat overfitting.

Flag lain:

- ``--no-fees``  : matikan biaya untuk perbandingan "PnL kotor".
- ``--gas-usd``  : override biaya gas USD per swap.
- ``--mev-bps``  : tambahan slippage MEV (bps).
- ``--debug``    : tampilkan filter mana yang paling sering memblokir entry.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from collections import Counter
from typing import List

import aiohttp

from src.backtest.costs import CostModel
from src.backtest.metrics import compare_runs, degradation_warning
from src.backtest.runner import BacktestResult, run_backtest
from src.config import Settings, load_settings
from src.data.ohlcv import OHLCVClient
from src.models import Candle


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Backtest ETH/USDC bot dengan biaya realistis")
    p.add_argument("--debug", action="store_true", help="Tampilkan filter blocking terbanyak")
    p.add_argument("--limit", type=int, default=400, help="Jumlah candle 1H (default 400)")
    p.add_argument(
        "--mode",
        choices=["full", "walkforward"],
        default="full",
        help="full = seluruh data, walkforward = split IS/OOS",
    )
    p.add_argument(
        "--is-ratio",
        type=float,
        default=0.70,
        help="Proporsi IN-SAMPLE pada mode walkforward (default 0.70)",
    )
    p.add_argument("--no-fees", action="store_true", help="Matikan biaya (untuk perbandingan)")
    p.add_argument("--gas-usd", type=float, default=0.20, help="Biaya gas USD per swap (default 0.20)")
    p.add_argument(
        "--mev-bps",
        type=float,
        default=5.0,
        help="Tambahan slippage MEV/sandwich dalam bps (default 5.0)",
    )
    p.add_argument(
        "--slip-ratio",
        type=float,
        default=0.5,
        help="Rasio slippage realistis vs slippage_bps di config (default 0.5)",
    )
    return p.parse_args()


def _build_cost_model(settings: Settings, args: argparse.Namespace) -> CostModel:
    if args.no_fees:
        return CostModel(pool_fee_pct=0.0, slippage_pct=0.0, gas_usd_per_swap=0.0)
    return CostModel.from_settings(
        settings,
        realistic_slippage_ratio=args.slip_ratio,
        mev_extra_bps=args.mev_bps,
        gas_usd_per_swap=args.gas_usd,
    )


def _print_header(settings: Settings, costs: CostModel, args: argparse.Namespace, n1: int, n4: int) -> None:
    bar = "=" * 60
    print(f"\n{bar}")
    print("  ETH/USDC Backtest — biaya realistis")
    print(bar)
    print(f"  Equity awal       : ${settings.account_equity_usd:,.0f}")
    print(f"  Mode              : {args.mode}")
    print(f"  Data 1H / 4H      : {n1} / {n4} candle")
    print(f"  Pool fee          : {costs.pool_fee_pct*100:.4f}%  (per swap)")
    print(f"  Slippage realisasi: {costs.slippage_pct*100:.4f}%  (per swap)")
    print(f"  Gas per swap      : ${costs.gas_usd_per_swap:.2f}")
    print(f"  Total cost / swap : {costs.total_swap_cost_pct*100:.4f}%  (round-trip ~ {costs.total_swap_cost_pct*200:.4f}%)")
    print(f"  SL / TP           : {settings.stop_loss_pct*100:.1f}% / {settings.take_profit_pct*100:.1f}%")
    print(f"  RSI threshold     : {settings.rsi_buy_threshold}")
    print(f"  EMA fast / slow   : {settings.ema_fast} / {settings.ema_slow}")
    print(f"{bar}\n")


def _print_block_reasons(res: BacktestResult, top: int = 10) -> None:
    if not res.block_reasons:
        return
    bar = "=" * 60
    print(f"{bar}")
    print("  TOP FILTER YANG MEMBLOKIR ENTRY")
    print(bar)
    counter = Counter(res.block_reasons)
    total = sum(counter.values())
    for reason, count in counter.most_common(top):
        pct = count / max(1, total) * 100
        print(f"  {count:5d}x ({pct:5.1f}%)  {reason}")
    print()


def _run_full(settings: Settings, c1: List[Candle], c4: List[Candle], costs: CostModel) -> BacktestResult:
    return run_backtest(settings, c1, c4, settings.account_equity_usd, cost_model=costs)


def _run_walkforward(
    settings: Settings,
    c1: List[Candle],
    c4: List[Candle],
    costs: CostModel,
    is_ratio: float,
) -> tuple[BacktestResult, BacktestResult, int]:
    """Split data 1H pada indeks split_idx; jalankan dua run independen."""

    is_ratio = max(0.4, min(0.9, is_ratio))
    warmup = settings.ema_slow + settings.rsi_period + 5
    usable_lo = warmup
    usable_hi = len(c1) - 1
    usable = max(0, usable_hi - usable_lo)
    if usable < 60:
        raise SystemExit(
            f"Data tidak cukup untuk walk-forward: hanya {usable} candle setelah warmup. "
            "Tambah --limit."
        )
    split_idx = usable_lo + int(usable * is_ratio)

    is_run = run_backtest(
        settings, c1, c4, settings.account_equity_usd,
        cost_model=costs, start_index=usable_lo, end_index=split_idx,
    )
    oos_run = run_backtest(
        settings, c1, c4, settings.account_equity_usd,
        cost_model=costs, start_index=split_idx, end_index=usable_hi,
    )
    return is_run, oos_run, split_idx


async def _fetch_data(settings: Settings, limit: int) -> tuple[List[Candle], List[Candle]]:
    async with aiohttp.ClientSession() as session:
        client = OHLCVClient(
            session,
            settings.pool_address,
            settings.ohlcv_provider,
            settings.dexscreener_pair_url,
        )
        print(f"Mengambil {limit} candle 1H & 4H dari {settings.ohlcv_provider}...")
        c1 = await client.get("1h", limit=limit)
        c4 = await client.get("4h", limit=limit)
    return c1, c4


async def _run(args: argparse.Namespace) -> None:
    if args.debug:
        logging.basicConfig(level=logging.DEBUG, format="%(levelname)s %(name)s: %(message)s")
    else:
        logging.basicConfig(level=logging.WARNING)

    settings = load_settings()
    costs = _build_cost_model(settings, args)

    c1, c4 = await _fetch_data(settings, args.limit)
    _print_header(settings, costs, args, len(c1), len(c4))

    if len(c1) < 80:
        print("[!]  WARNING: Data terlalu sedikit untuk kesimpulan yang andal (< 80 candle 1H).")
        print("   Minimal 200+ untuk full backtest, 400+ untuk walk-forward.\n")

    if args.mode == "full":
        res = _run_full(settings, c1, c4, costs)
        bar = "=" * 60
        print(f"{bar}")
        print("  HASIL BACKTEST (full data)")
        print(bar)
        print(res.metrics.summary_table())
        print(bar + "\n")
        if res.metrics.trades == 0:
            print("[!]  trades=0 - tidak ada sinyal entry yang terpenuhi.")
            print("   Jalankan dengan --debug untuk lihat filter mana yang memblokir.\n")
        if args.debug:
            _print_block_reasons(res)
        return

    # walkforward
    is_run, oos_run, split_idx = _run_walkforward(settings, c1, c4, costs, args.is_ratio)
    bar = "=" * 60
    print(f"{bar}")
    print(f"  WALK-FORWARD  (split @ index {split_idx})")
    print(bar)
    print(f"\n  >> IN-SAMPLE")
    print(is_run.metrics.summary_table())
    print(f"\n  >> OUT-OF-SAMPLE (data yang strategi belum 'lihat')")
    print(oos_run.metrics.summary_table())

    print(f"\n{bar}")
    print("  PERBANDINGAN")
    print(bar)
    print(compare_runs("IN-SAMPLE", is_run.metrics, "OUT-OF-SAMPLE", oos_run.metrics))

    warn = degradation_warning(is_run.metrics, oos_run.metrics)
    print(f"\n{bar}")
    if warn:
        print("  [!]  PERINGATAN OVERFITTING")
        print(bar)
        print(f"  {warn}")
    else:
        print("  [OK] Tidak terdeteksi degradasi besar antar segmen")
        print(bar)
    print()

    if args.debug:
        print("\n>> Block reasons IN-SAMPLE:")
        _print_block_reasons(is_run)
        print(">> Block reasons OUT-OF-SAMPLE:")
        _print_block_reasons(oos_run)


def main() -> None:
    args = parse_args()
    asyncio.run(_run(args))


if __name__ == "__main__":
    main()
