"""Fast tuning: uses cached data, minimal variants."""
import sys
sys.path.insert(0, ".")
import asyncio
from dataclasses import replace
import aiohttp
from src.accumulator_swing.backtest import run_backtest
from src.accumulator_swing.policy import SwingPolicyConfig
from src.backtest.costs import CostModel
from src.config import load_settings
from src.data.ohlcv import OHLCVClient

async def main():
    s = load_settings()
    costs = CostModel.from_settings(s)
    cfg = SwingPolicyConfig.from_settings(s)
    async with aiohttp.ClientSession() as sess:
        cl = OHLCVClient(sess, s.pool_address, s.ohlcv_provider, s.dexscreener_pair_url)
        c1 = await cl.get("1h", limit=800)
        c4 = await cl.get("4h", limit=220)
    if not c1:
        print("No data"); return
    bh = (c1[-1].close/c1[0].close-1)*100
    print(f"Data: {len(c1)} bars | B&H: {bh:+.1f}%\n")
    variants = [
        ("baseline", cfg),
        ("sell_rsi=70", replace(cfg, sell_rsi_min=70.0)),
        ("sell_rsi=72", replace(cfg, sell_rsi_min=72.0)),
        ("buy_rsi=33", replace(cfg, buy_rsi_max=33.0)),
        ("buy_rsi=35", replace(cfg, buy_rsi_max=35.0)),
        ("no_rejection", replace(cfg, buy_require_rejection=False)),
        ("ema_gate=OFF", replace(cfg, buy_disable_ema_gate=True)),
        ("bull_block=ON", replace(cfg, bull_block_sell=True)),
        ("sell_t=40%", replace(cfg, sell_tranche_pct=0.40)),
        ("buy_t=45%", replace(cfg, buy_tranche_pct=0.45)),
        ("cooldown=8h", replace(cfg, sell_cooldown_hours=8, buy_cooldown_hours=8)),
        ("COMBO1", replace(cfg, sell_rsi_min=70, buy_rsi_max=33, buy_require_rejection=False, buy_disable_ema_gate=True)),
        ("COMBO2", replace(cfg, sell_rsi_min=72, bull_block_sell=True, buy_disable_ema_gate=True)),
        ("COMBO3", replace(cfg, sell_rsi_min=70, buy_rsi_max=35, buy_require_rejection=False, sell_tranche_pct=0.40, buy_tranche_pct=0.45)),
    ]
    hdr = f"{'Name':<20}{'Trades':>6}{'Trips':>6}{'ETH':>9}{'Grw%':>8}{'PF':>7}{'DD%':>7}"
    print(hdr)
    print("-"*len(hdr))
    for name, c in variants:
        r = run_backtest(s, c1, c4, initial_eth=0, initial_usdc=6300, cfg=c, cost_model=costs)
        pf = "inf" if r.profit_factor==float("inf") else f"{r.profit_factor:.2f}"
        print(f"  {name:<18}{r.trades:>6}{r.round_trips:>6}{r.final_eth:>9.4f}{r.eth_growth_pct:>+8.2f}{pf:>7}{r.max_drawdown_pct:>7.2f}")
    print("\nDone!")

if __name__=="__main__":
    asyncio.run(main())
