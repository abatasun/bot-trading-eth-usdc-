"""Compare: with vs without bottom detector boost."""
import sys
sys.path.insert(0, ".")
from dataclasses import replace
from pathlib import Path
from src.accumulator_swing.backtest import run_backtest
from src.accumulator_swing.policy import SwingPolicyConfig
from src.backtest.costs import CostModel
from src.config import load_settings
from src.models import Candle
import csv

def load_csv(path):
    candles = []
    with open(path, "r", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            try:
                candles.append(Candle(ts=int(float(r["ts"])), open=float(r["open"]),
                    high=float(r["high"]), low=float(r["low"]),
                    close=float(r["close"]), volume=float(r["volume"])))
            except: continue
    candles.sort(key=lambda c: c.ts)
    return candles

s = load_settings()
costs = CostModel.from_settings(s)
cfg = SwingPolicyConfig.from_settings(s)

c1 = load_csv("data/ethusdt_1h.csv")[-5000:]
c4 = load_csv("data/ethusdt_4h.csv")[-1250:]
print(f"Data: {len(c1)} 1H bars | {c1[0].close:.0f} -> {c1[-1].close:.0f}")

variants = [
    ("WITH bottom boost (current)", cfg),
    ("WITHOUT bottom boost", replace(cfg, bottom_boost_enabled=False)),
    ("Bottom boost + RSI relaxed=38", replace(cfg, bottom_rsi_relaxed=38.0)),
    ("Bottom boost + threshold=0.3", replace(cfg, bottom_boost_threshold=0.3)),
]

print(f"\n{'Variant':<35} {'Trades':>6} {'ETH end':>9} {'Growth%':>8}")
print("-" * 65)
for name, c in variants:
    r = run_backtest(s, c1, c4, initial_eth=3, initial_usdc=1000, cfg=c, cost_model=costs)
    print(f"  {name:<33} {r.trades:>6} {r.final_eth:>9.4f} {r.eth_growth_pct:>+8.2f}")
print("\nDone!")
