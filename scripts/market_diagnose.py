"""Diagnose karakteristik 60 hari terakhir ETH dan jalankan kedua strategi
di tiga regime synthetic (uptrend, range, downtrend) untuk lihat profil
strategi mana cocok di mana.
"""

from __future__ import annotations

import asyncio
import math
import random
import statistics
from typing import List

import aiohttp
import numpy as np

from src.backtest.costs import CostModel
from src.backtest.runner import run_backtest
from src.config import load_settings
from src.data.ohlcv import OHLCVClient
from src.indicators.technical import adx
from src.models import Candle


def make_regime(n: int, drift: float, vol: float, seed: int = 1) -> List[Candle]:
    rng = random.Random(seed)
    out = []
    price = 3000.0
    ts = 1_700_000_000
    for i in range(n):
        new = max(1.0, price * (1.0 + drift + rng.gauss(0, vol)))
        hi = max(price, new) * (1.0 + abs(rng.gauss(0, vol * 0.3)))
        lo = min(price, new) * (1.0 - abs(rng.gauss(0, vol * 0.3)))
        v = abs(rng.gauss(2_500_000, 500_000))
        out.append(Candle(ts=ts + i * 3600, open=price, high=hi, low=lo, close=new, volume=v))
        price = new
    return out


def aggregate_4h(c1):
    out = []
    for j in range(0, len(c1) - 3, 4):
        chunk = c1[j : j + 4]
        out.append(
            Candle(
                ts=chunk[-1].ts,
                open=chunk[0].open,
                high=max(x.high for x in chunk),
                low=min(x.low for x in chunk),
                close=chunk[-1].close,
                volume=sum(x.volume for x in chunk),
            )
        )
    return out


def diagnose_real(c1: List[Candle]) -> None:
    closes = np.array([c.close for c in c1], dtype=float)
    highs = np.array([c.high for c in c1], dtype=float)
    lows = np.array([c.low for c in c1], dtype=float)
    rets = np.diff(closes) / closes[:-1]
    a = adx(highs, lows, closes, 14)
    a_valid = a[~np.isnan(a)]
    print("=== Karakteristik data ETH 1H nyata ===")
    print(f"  Bar         : {len(c1)}")
    print(f"  Harga       : {closes[0]:.0f} -> {closes[-1]:.0f}  ({(closes[-1]/closes[0]-1)*100:+.1f}%)")
    print(f"  Vol per bar : {statistics.stdev(rets)*100:.3f}% (stdev return)")
    print(f"  Drift       : {statistics.mean(rets)*100:.4f}%/bar")
    print(f"  ADX rata2   : {a_valid.mean():.1f}  (>=22 = trend cukup, <20 = range)")
    pct_trend = (a_valid >= 22).mean() * 100
    print(f"  ADX>=22     : {pct_trend:.1f}% dari waktu")


def run_one(settings, c1, c4, name: str) -> None:
    cost = CostModel.from_settings(settings)
    res = run_backtest(settings, c1, c4, settings.account_equity_usd, cost_model=cost)
    m = res.metrics
    pf = "inf" if m.profit_factor == float("inf") else f"{m.profit_factor:.2f}"
    print(
        f"  {name:<22} trades={m.trades:>3}  win={m.win_rate*100:>5.1f}%  "
        f"PnL=${m.pnl_usd:>+8,.0f}  PF={pf:>5}  expect=${m.expectancy:>+7.2f}  DD={m.max_drawdown_pct:>5.2f}%"
    )


async def main() -> None:
    base = load_settings()
    base.min_volume_usd_1h = 0.0  # synthetic data tidak realistis untuk dollar volume

    async with aiohttp.ClientSession() as session:
        client = OHLCVClient(session, base.pool_address, base.ohlcv_provider, base.dexscreener_pair_url)
        print("Mengambil 1500 candle ETH 1H nyata...")
        c1_real = await client.get("1h", limit=1500)
        c4_real = await client.get("4h", limit=1500)

    diagnose_real(c1_real)
    print()

    print("=== Performa di DATA NYATA (60 hari terakhir) ===")
    for name, override in [
        ("baseline-pullback", {"strategy": "pullback", "enable_trailing": True, "enable_early_entry": True}),
        ("breakout-atr", {"strategy": "breakout"}),
    ]:
        s = base.model_copy(update=override)
        s.min_volume_usd_1h = 500_000.0  # restore default untuk data nyata
        run_one(s, c1_real, c4_real, name)
    print()

    # Synthetic regimes — confirm profil strategi
    n = 800
    regimes = [
        ("UPTREND",   make_regime(n, drift=+0.0015, vol=0.005, seed=10)),
        ("RANGE",     make_regime(n, drift=0.0,     vol=0.006, seed=11)),
        ("DOWNTREND", make_regime(n, drift=-0.0015, vol=0.005, seed=12)),
        ("CHOPPY",    make_regime(n, drift=0.0,     vol=0.012, seed=13)),
    ]
    for label, c1 in regimes:
        c4 = aggregate_4h(c1)
        roi = (c1[-1].close / c1[0].close - 1) * 100
        print(f"=== Synthetic {label}  (B&H {roi:+.1f}%) ===")
        for name, override in [
            ("baseline-pullback", {"strategy": "pullback", "enable_trailing": True, "enable_early_entry": True}),
            ("breakout-atr", {"strategy": "breakout"}),
        ]:
            s = base.model_copy(update=override)
            s.min_volume_usd_1h = 0.0  # synthetic
            run_one(s, c1, c4, name)
        print()


if __name__ == "__main__":
    asyncio.run(main())
