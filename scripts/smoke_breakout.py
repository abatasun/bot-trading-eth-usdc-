"""Sanity check strategi breakout pada synthetic strong uptrend.

Tujuan: memastikan kode breakout (ADX, ATR, Donchian, sizing ATR) benar.
Kalau di uptrend kuat strategi tetap rugi besar, kemungkinan ada bug.
"""

from __future__ import annotations

import math
import random
from typing import List

from src.backtest.costs import CostModel
from src.backtest.runner import run_backtest
from src.config import load_settings
from src.models import Candle


def make_uptrend(n: int = 800, seed: int = 7) -> List[Candle]:
    rng = random.Random(seed)
    candles: List[Candle] = []
    price = 2500.0
    ts = 1_700_000_000
    for i in range(n):
        # Uptrend kuat: drift +0.15%/jam + noise. Pasti banyak breakout valid.
        drift = 0.0015
        shock = rng.gauss(0, 0.005)
        new = max(1.0, price * (1.0 + drift + shock))
        hi = max(price, new) * (1.0 + abs(rng.gauss(0, 0.0015)))
        lo = min(price, new) * (1.0 - abs(rng.gauss(0, 0.0015)))
        vol = abs(rng.gauss(3_000_000, 500_000))
        candles.append(Candle(ts=ts + i * 3600, open=price, high=hi, low=lo, close=new, volume=vol))
        price = new
    return candles


def aggregate_4h(c1: List[Candle]) -> List[Candle]:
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


def main() -> None:
    settings = load_settings()
    settings.min_volume_usd_1h = 0.0
    settings.strategy = "breakout"

    c1 = make_uptrend(800)
    c4 = aggregate_4h(c1)
    print(f"Synthetic uptrend: {len(c1)} candle 1H")
    print(f"Harga: {c1[0].close:.0f} -> {c1[-1].close:.0f}  (ROI buy&hold: {(c1[-1].close/c1[0].close-1)*100:+.1f}%)")

    realistic = CostModel.from_settings(settings)
    res = run_backtest(settings, c1, c4, settings.account_equity_usd, cost_model=realistic)

    print("\n=== BREAKOUT-ATR di strong uptrend (sanity) ===")
    print(res.metrics.summary_table())

    if res.metrics.trades >= 5 and res.metrics.profit_factor > 1.0 and res.metrics.expectancy > 0:
        print("\n[OK] Kode breakout berfungsi: profit di uptrend kuat (sesuai harapan)")
    elif res.metrics.trades < 5:
        print("\n[!]  Trade < 5 di uptrend kuat — kemungkinan filter (ADX/volume) terlalu ketat")
    else:
        print(f"\n[!]  Rugi di uptrend kuat (PF {res.metrics.profit_factor:.2f}) — kemungkinan ada bug")


if __name__ == "__main__":
    main()
