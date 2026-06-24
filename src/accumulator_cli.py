"""CLI untuk backtest accumulator pada data ETH 1H nyata.

Kontras dengan ``backtest_cli.py`` (yang mengukur PnL trading), CLI ini
mengukur **akumulasi ETH** dengan tiga aturan beli:
- Weekly DCA tetap
- Dip 24h
- Drawdown dari ATH N hari

Output: jumlah ETH terkumpul + perbandingan vs lump-sum & vs weekly-only.

Contoh:
    python -m src.accumulator_cli --limit 2000 --usdc 6300
    python -m src.accumulator_cli --limit 2000 --usdc 6300 --weekly-usd 100 --dip-pct 7 --dip-usd 200
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import logging
from collections import Counter
from pathlib import Path
from typing import List

import aiohttp

from src.accumulator.backtest import run_backtest
from src.accumulator.policy import AccumulatorConfig
from src.backtest.costs import CostModel
from src.config import load_settings
from src.data.ohlcv import OHLCVClient
from src.models import Candle


def _load_candles_csv(path: str, limit: int) -> List[Candle]:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Data file tidak ditemukan: {path}")
    rows: List[Candle] = []
    with p.open("r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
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
    seen = set()
    deduped: List[Candle] = []
    for c in rows:
        if c.ts in seen:
            continue
        seen.add(c.ts)
        deduped.append(c)
    if limit > 0 and len(deduped) > limit:
        deduped = deduped[-limit:]
    return deduped


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Backtest accumulator (akumulasi ETH dari USDC)")
    p.add_argument("--limit", type=int, default=2000, help="Jumlah candle 1H (default 2000)")
    p.add_argument("--usdc", type=float, default=6300.0, help="Modal USDC awal")

    g = p.add_argument_group("weekly DCA")
    g.add_argument("--weekly-usd", type=float, default=50.0)
    g.add_argument("--weekly-days", type=int, default=7)
    g.add_argument("--no-weekly", action="store_true")

    g = p.add_argument_group("dip 24h")
    g.add_argument("--dip-pct", type=float, default=7.0)
    g.add_argument("--dip-usd", type=float, default=100.0)
    g.add_argument("--dip-cooldown-h", type=float, default=24.0)
    g.add_argument("--no-dip", action="store_true")

    g = p.add_argument_group("drawdown")
    g.add_argument("--dd-pct", type=float, default=15.0)
    g.add_argument("--dd-lookback-d", type=int, default=30)
    g.add_argument("--dd-usd", type=float, default=200.0)
    g.add_argument("--dd-cooldown-h", type=float, default=48.0)
    g.add_argument("--no-dd", action="store_true")

    g = p.add_argument_group("fee model")
    g.add_argument("--gas-usd", type=float, default=0.20)
    g.add_argument("--mev-bps", type=float, default=5.0)
    g.add_argument("--slip-ratio", type=float, default=0.5)

    p.add_argument("--debug", action="store_true")
    p.add_argument("--data-1h", help="Path CSV 1H candle (override API)")
    return p.parse_args()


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


async def _amain(args: argparse.Namespace) -> None:
    if args.debug:
        logging.basicConfig(level=logging.DEBUG, format="%(levelname)s %(name)s: %(message)s")
    else:
        logging.basicConfig(level=logging.WARNING)

    settings = load_settings()
    cfg = _build_cfg(args)

    bar = "=" * 60
    print(f"\n{bar}")
    print("  ETH ACCUMULATOR — BACKTEST")
    print(bar)
    print(f"  Modal awal       : ${args.usdc:,.0f} USDC")
    print(f"  Weekly DCA       : ${cfg.weekly_usd}/buy tiap {cfg.weekly_interval_days}d  "
          f"[{'on' if cfg.enable_weekly else 'off'}]")
    print(f"  Dip 24h          : >= {cfg.dip_24h_pct}% turun = +${cfg.dip_24h_usd}  "
          f"cd {cfg.dip_24h_cooldown_hours}h  [{'on' if cfg.enable_dip_24h else 'off'}]")
    print(f"  Drawdown {cfg.dd_lookback_days}d   : >= {cfg.dd_pct}% dari high = +${cfg.dd_usd}  "
          f"cd {cfg.dd_cooldown_hours}h  [{'on' if cfg.enable_dd else 'off'}]")
    print(bar)

    if args.data_1h:
        print(f"\nMembaca CSV: {args.data_1h}")
        c1 = _load_candles_csv(args.data_1h, args.limit)
    else:
        async with aiohttp.ClientSession() as session:
            client = OHLCVClient(
                session,
                settings.pool_address,
                settings.ohlcv_provider,
                settings.dexscreener_pair_url,
            )
            print(f"\nMengambil {args.limit} candle 1H ETH dari {settings.ohlcv_provider}...")
            c1 = await client.get("1h", limit=args.limit)

    print(f"  Data: {len(c1)} candle  "
          f"({c1[0].close:.0f} -> {c1[-1].close:.0f}  "
          f"{(c1[-1].close/c1[0].close-1)*100:+.1f}%)\n")

    costs = CostModel.from_settings(
        settings,
        realistic_slippage_ratio=args.slip_ratio,
        mev_extra_bps=args.mev_bps,
        gas_usd_per_swap=args.gas_usd,
    )
    print(f"  Cost per swap: {costs.total_swap_cost_pct*100:.4f}% + ${costs.gas_usd_per_swap}/swap\n")

    res = run_backtest(settings, c1, args.usdc, cfg, cost_model=costs)
    print(res.summary(args.usdc))

    # Breakdown reason
    if res.trades:
        print("\n  TRANSAKSI PER ATURAN")
        cnt = Counter()
        for t in res.trades:
            base = t.reason.split("_")[0]
            if t.reason.startswith("dip_24h"):
                base = "dip_24h"
            elif t.reason.startswith("drawdown"):
                base = "drawdown"
            cnt[base] += 1
        for k, v in sorted(cnt.items(), key=lambda kv: -kv[1]):
            print(f"  - {k:<12}: {v} kali")
    print()


def main() -> None:
    args = parse_args()
    asyncio.run(_amain(args))


if __name__ == "__main__":
    main()
