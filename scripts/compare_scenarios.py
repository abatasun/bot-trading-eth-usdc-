"""Bandingkan 3 skenario swing-accumulator dengan data yang sama (1 fetch).

Tujuan: lihat trade-off antara default vs agresif vs high-frequency
tanpa harus fetch CoinGecko 3× (yang sering kena rate limit).
"""
from __future__ import annotations

import asyncio
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import aiohttp

from src.accumulator_swing.backtest import run_backtest
from src.accumulator_swing.policy import SwingPolicyConfig
from src.backtest.costs import CostModel
from src.config import load_settings
from src.data.ohlcv import OHLCVClient


SCENARIOS = [
    ("Default (30/35)",   {}),
    ("Agresif (50/50)",   {"sell_tranche_pct": 0.5, "buy_tranche_pct": 0.5}),
    ("High-freq",          {"sell_rsi_min": 70.0, "buy_rsi_max": 35.0,
                             "buy_require_rejection": False}),
    ("EMA-loose 4%",      {"sell_dist_ema_pct": 4.0}),
    ("EMA-loose 3% +/-",  {"sell_dist_ema_pct": 3.0, "buy_dist_ema_pct": -1.5}),
    ("EMA-loose 2% +/-",  {"sell_dist_ema_pct": 2.0, "buy_dist_ema_pct": -1.0,
                             "buy_require_rejection": False}),
]


async def main() -> None:
    settings = load_settings()
    base_cfg = SwingPolicyConfig.from_settings(settings)
    costs = CostModel.from_settings(settings)

    print("Mengambil 2000 candle 1H + 4H (sekali saja)...")
    async with aiohttp.ClientSession() as session:
        client = OHLCVClient(
            session,
            settings.pool_address,
            settings.ohlcv_provider,
            settings.dexscreener_pair_url,
        )
        c1 = await client.get("1h", limit=2000)
        c4 = await client.get("4h", limit=500)

    if not c1:
        print("Gagal ambil data.")
        return

    print(f"Data: {len(c1)} bar 1H ({c1[0].close:.0f} -> {c1[-1].close:.0f}, "
          f"{(c1[-1].close/c1[0].close-1)*100:+.1f}%)\n")

    print("Cost per swap:", f"{costs.total_swap_cost_pct*100:.4f}%",
          f"+ ${costs.gas_usd_per_swap}/swap\n")

    # Header
    print(f"  {'Skenario':<20}{'Trades':>7}{'RT':>4}{'W/L':>6}"
          f"{'ETH gain':>10}{'Growth%':>9}{'PF-ETH':>8}{'PF-USD':>8}{'MaxDD%':>8}")
    print("  " + "-" * 88)

    results = []
    for name, override in SCENARIOS:
        cfg = replace(base_cfg, **override)
        res = run_backtest(
            settings, c1, c4,
            initial_eth=0.5, initial_usdc=2000.0,
            cfg=cfg, cost_model=costs,
        )
        results.append((name, res))

        eth_pf = "inf" if res.eth_profit_factor == float("inf") else f"{res.eth_profit_factor:.2f}"
        usd_pf = "inf" if res.profit_factor == float("inf") else f"{res.profit_factor:.2f}"
        wl = f"{res.wins}/{res.losses}"
        print(
            f"  {name:<20}"
            f"{res.trades:>7}{res.round_trips:>4}{wl:>6}"
            f"{res.eth_accumulated:>+10.4f}"
            f"{res.eth_growth_pct:>+9.2f}"
            f"{eth_pf:>8}{usd_pf:>8}{res.max_drawdown_pct:>8.2f}"
        )

    print("\n  Penjelasan kolom:")
    print("    Trades  : total eksekusi (BUY + SELL)")
    print("    RT      : round-trips (SELL kemudian di-BUY balik)")
    print("    W/L     : win/loss berdasar ETH gain per RT")
    print("    ETH gain: total ETH bertambah (final - initial)")
    print("    Growth%: persen pertumbuhan ETH dari initial")
    print("    PF-ETH : profit factor berdasar ETH (>1 = strategi nambah ETH)")
    print("    PF-USD : profit factor USD (legacy, sering misleading di accumulator)")
    print("    MaxDD%: drawdown terbesar dari peak equity USD")

    # Rekomendasi sederhana
    best = max(results, key=lambda x: x[1].eth_growth_pct)
    print(f"\n  Pemenang ETH growth : {best[0]} ({best[1].eth_growth_pct:+.2f}%)")
    safest = min(results, key=lambda x: x[1].max_drawdown_pct)
    print(f"  Paling aman (DD)    : {safest[0]} ({safest[1].max_drawdown_pct:.2f}% DD)")


if __name__ == "__main__":
    asyncio.run(main())
