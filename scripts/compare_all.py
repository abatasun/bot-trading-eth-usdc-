"""Compare ALL strategies on the same 3.5 year data.

Strategies compared:
1. Swing Accumulator (current production settings)
2. Swing Accumulator (aggressive: no bull_block, lower RSI)
3. Swing Accumulator (conservative: higher RSI thresholds)
4. Simple DCA (buy every dip RSI<40, never sell)
5. Buy & Hold (benchmark)

Uses local CSV data (data/eth_1h.csv, data/eth_4h.csv).
"""
import sys
sys.path.insert(0, ".")

from dataclasses import replace
from pathlib import Path

from src.accumulator_swing.backtest import run_backtest
from src.accumulator_swing.policy import SwingPolicyConfig
from src.backtest.costs import CostModel
from src.config import load_settings
from src.models import Candle


def load_csv(path: str) -> list:
    import csv
    candles = []
    with open(path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for r in reader:
            try:
                candles.append(Candle(
                    ts=int(float(r["ts"])),
                    open=float(r["open"]),
                    high=float(r["high"]),
                    low=float(r["low"]),
                    close=float(r["close"]),
                    volume=float(r["volume"]),
                ))
            except (KeyError, ValueError):
                continue
    candles.sort(key=lambda c: c.ts)
    return candles


def main():
    settings = load_settings()
    costs = CostModel.from_settings(settings)
    base_cfg = SwingPolicyConfig.from_settings(settings)

    # Load data
    p1h = Path("data/ethusdt_1h.csv")
    p4h = Path("data/ethusdt_4h.csv")
    if not p1h.exists():
        p1h = Path("data/eth_1h.csv")
        p4h = Path("data/eth_4h.csv")
    if not p1h.exists() or not p4h.exists():
        print("Data files not found. Run: python scripts/download_historical.py")
        return

    c1 = load_csv(str(p1h))
    c4 = load_csv(str(p4h))
    print(f"Data: {len(c1)} bars 1H | {len(c4)} bars 4H")
    print(f"Period: {c1[0].close:.0f} -> {c1[-1].close:.0f} "
          f"({(c1[-1].close/c1[0].close-1)*100:+.1f}%)")
    print(f"Cost: {costs.total_swap_cost_pct*100:.4f}% + ${costs.gas_usd_per_swap}/swap")
    print()

    # Starting capital
    eth0 = 3.0
    usdc0 = 1000.0
    initial_value = eth0 * c1[0].close + usdc0

    # Define strategies
    strategies = [
        ("1. Production (current)", base_cfg),
        ("2. No bull_block", replace(base_cfg, bull_block_sell=False)),
        ("3. Aggressive sell", replace(base_cfg,
            bull_block_sell=False,
            sell_rsi_min=68.0,
            sell_dist_ema_pct=3.0,
            sell_volume_spike=1.2,
        )),
        ("4. Conservative", replace(base_cfg,
            buy_rsi_max=25.0,
            sell_rsi_min=80.0,
            sell_dist_ema_pct=8.0,
        )),
        ("5. No rejection + RSI30", replace(base_cfg,
            buy_rsi_max=30.0,
            buy_require_rejection=False,
        )),
        ("6. Shallow OFF", replace(base_cfg, enable_shallow_buy=False)),
        ("7. Max tranches", replace(base_cfg,
            sell_max_tranches=5,
            buy_max_tranches=5,
            sell_tranche_pct=0.20,
            buy_tranche_pct=0.25,
        )),
        ("8. Short cooldown", replace(base_cfg,
            sell_cooldown_hours=6.0,
            buy_cooldown_hours=6.0,
        )),
        ("9. BTC block OFF", replace(base_cfg,
            btc_block_sell_overbought=False,
        )),
        ("10. All blocks OFF", replace(base_cfg,
            bull_block_sell=False,
            btc_block_sell_overbought=False,
            mtf_block_sell_1d_parabolic=False,
        )),
    ]

    # Buy & Hold benchmark
    bh_eth = eth0 + usdc0 / c1[0].close
    bh_final_value = bh_eth * c1[-1].close
    bh_growth = (bh_eth - eth0) / eth0 * 100 if eth0 > 0 else 0

    print(f"{'Strategy':<28} {'Trades':>6} {'Trips':>5} {'ETH end':>9} "
          f"{'Growth%':>8} {'PF':>6} {'DD%':>6} {'$Value':>8}")
    print("=" * 90)
    print(f"  {'Buy & Hold':<26} {'—':>6} {'—':>5} {bh_eth:>9.4f} "
          f"{'—':>8} {'—':>6} {'—':>6} {bh_final_value:>8.0f}")
    print("-" * 90)

    results = []
    for name, cfg in strategies:
        res = run_backtest(settings, c1, c4, initial_eth=eth0, initial_usdc=usdc0,
                           cfg=cfg, cost_model=costs)
        final_value = res.final_eth * c1[-1].close + 62  # approx remaining USDC
        pf = "inf" if res.profit_factor == float("inf") else f"{res.profit_factor:.2f}"
        print(f"  {name:<26} {res.trades:>6} {res.round_trips:>5} {res.final_eth:>9.4f} "
              f"{res.eth_growth_pct:>+8.2f} {pf:>6} {res.max_drawdown_pct:>6.1f} "
              f"{final_value:>8.0f}")
        results.append((name, res))

    print("=" * 90)

    # Find best
    best = max(results, key=lambda x: x[1].eth_growth_pct)
    print(f"\n  BEST: {best[0]} → ETH growth {best[1].eth_growth_pct:+.2f}%")

    # Find best with round-trips
    with_trips = [(n, r) for n, r in results if r.round_trips > 0]
    if with_trips:
        best_active = max(with_trips, key=lambda x: x[1].eth_growth_pct)
        print(f"  BEST (active trading): {best_active[0]} → "
              f"ETH growth {best_active[1].eth_growth_pct:+.2f}% "
              f"({best_active[1].round_trips} trips, PF={best_active[1].profit_factor:.2f})")

    print()


if __name__ == "__main__":
    main()
