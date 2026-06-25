"""Quick tuning: test key parameter variations and report results.

Faster than full grid — tests the most impactful parameters only.
"""
import sys
sys.path.insert(0, ".")

import asyncio
from dataclasses import replace
from typing import List, Tuple

import aiohttp

from src.accumulator_swing.backtest import run_backtest
from src.accumulator_swing.policy import SwingPolicyConfig
from src.backtest.costs import CostModel
from src.config import load_settings
from src.data.ohlcv import OHLCVClient
from src.models import Candle


async def fetch_data(limit: int = 1000):
    settings = load_settings()
    async with aiohttp.ClientSession() as session:
        client = OHLCVClient(
            session, settings.pool_address,
            settings.ohlcv_provider, settings.dexscreener_pair_url,
        )
        c1 = await client.get("1h", limit=limit)
        c4 = await client.get("4h", limit=max(220, limit // 4))
    return c1, c4


def run_variant(settings, c1, c4, cfg, costs, eth=0, usdc=6300):
    res = run_backtest(settings, c1, c4, initial_eth=eth, initial_usdc=usdc,
                       cfg=cfg, cost_model=costs)
    return res


async def main():
    settings = load_settings()
    costs = CostModel.from_settings(settings)
    base_cfg = SwingPolicyConfig.from_settings(settings)

    print("Fetching 1000 candles...")
    c1, c4 = await fetch_data(1000)
    if not c1:
        print("No data")
        return

    bh_pct = (c1[-1].close / c1[0].close - 1) * 100
    print(f"Data: {len(c1)} bars | {c1[0].close:.0f} -> {c1[-1].close:.0f} ({bh_pct:+.1f}%)")
    print()

    # Define variants to test
    variants: List[Tuple[str, SwingPolicyConfig]] = [
        ("baseline (current)", base_cfg),
        # RSI thresholds
        ("sell_rsi=70", replace(base_cfg, sell_rsi_min=70.0)),
        ("sell_rsi=72", replace(base_cfg, sell_rsi_min=72.0)),
        ("sell_rsi=78", replace(base_cfg, sell_rsi_min=78.0)),
        ("buy_rsi=25", replace(base_cfg, buy_rsi_max=25.0)),
        ("buy_rsi=33", replace(base_cfg, buy_rsi_max=33.0)),
        ("buy_rsi=35", replace(base_cfg, buy_rsi_max=35.0)),
        # Tranche sizes
        ("sell_tranche=20%", replace(base_cfg, sell_tranche_pct=0.20)),
        ("sell_tranche=40%", replace(base_cfg, sell_tranche_pct=0.40)),
        ("buy_tranche=25%", replace(base_cfg, buy_tranche_pct=0.25)),
        ("buy_tranche=45%", replace(base_cfg, buy_tranche_pct=0.45)),
        # EMA distance
        ("sell_dist=4%", replace(base_cfg, sell_dist_ema_pct=4.0)),
        ("sell_dist=8%", replace(base_cfg, sell_dist_ema_pct=8.0)),
        ("buy_dist=-2%", replace(base_cfg, buy_dist_ema_pct=-2.0)),
        ("buy_dist=-4%", replace(base_cfg, buy_dist_ema_pct=-4.0)),
        # Cooldown
        ("cooldown=8h", replace(base_cfg, sell_cooldown_hours=8.0, buy_cooldown_hours=8.0)),
        ("cooldown=18h", replace(base_cfg, sell_cooldown_hours=18.0, buy_cooldown_hours=18.0)),
        # Skip rejection requirement
        ("no_rejection", replace(base_cfg, buy_require_rejection=False)),
        # Bull block sell
        ("bull_block_sell=ON", replace(base_cfg, bull_block_sell=True)),
        # BTC block
        ("btc_block=ON (rsi70)", replace(base_cfg, btc_block_sell_overbought=True, btc_overbought_rsi=70.0)),
        # Disable EMA gate
        ("ema_gate=OFF", replace(base_cfg, buy_disable_ema_gate=True)),
        # Shallow buy tuning
        ("shallow_rsi=45", replace(base_cfg, shallow_rsi_max=45.0)),
        ("shallow=OFF", replace(base_cfg, enable_shallow_buy=False)),
        # Combined best (hypothesis)
        ("COMBO: rsi70+no_reject+ema_off", replace(base_cfg,
            sell_rsi_min=70.0, buy_require_rejection=False,
            buy_disable_ema_gate=True)),
        ("COMBO: rsi72+bull_block+btc", replace(base_cfg,
            sell_rsi_min=72.0, bull_block_sell=True,
            btc_block_sell_overbought=True)),
    ]

    print(f"{'Variant':<35} {'Trades':>6} {'Trips':>5} {'ETH end':>10} "
          f"{'Growth%':>8} {'PF':>6} {'MaxDD%':>7}")
    print("-" * 90)

    for name, cfg in variants:
        res = run_variant(settings, c1, c4, cfg, costs)
        pf = "inf" if res.profit_factor == float("inf") else f"{res.profit_factor:.2f}"
        print(f"  {name:<33} {res.trades:>6} {res.round_trips:>5} "
              f"{res.final_eth:>10.4f} {res.eth_growth_pct:>+8.2f} "
              f"{pf:>6} {res.max_drawdown_pct:>7.2f}")

    print()
    print("Pick the variant with highest Growth% AND reasonable round-trips.")
    print("Then validate with walk-forward before applying to live.")


if __name__ == "__main__":
    asyncio.run(main())
