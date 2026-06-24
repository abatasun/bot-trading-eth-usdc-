"""Asset Rotation Backtest (ETH-only simplified)"""
import asyncio
import aiohttp
from src.config import load_settings
from src.data.ohlcv import OHLCVClient
from src.asset_rotation.config import ARConfig
from src.asset_rotation.analyzer import analyze_all
from src.backtest.costs import CostModel

async def fetch(limit=2000):
    s = load_settings()
    async with aiohttp.ClientSession() as session:
        c = OHLCVClient(session, s.pool_address, s.ohlcv_provider, s.dexscreener_pair_url)
        return await c.get("4h", limit=limit)

def backtest(candles):
    cfg = ARConfig()
    c = CostModel.default()
    cash, eth = cfg.initial_cash, 0.0
    for i, cn in enumerate(candles[200:], 200):
        w = candles[i-200:i+1]
        d = [{"timestamp":x.ts, "open":x.open, "high":x.high, "low":x.low, "close":x.close, "volume":x.volume} for x in w]
        s = analyze_all({"ETH": d}, cfg)
        if "ETH" not in s: continue
        sc = s["ETH"].composite_score
        eq = cash + eth*cn.close
        if sc >= cfg.rotation_threshold and cash > 100:
            u = eq*cfg.tranche_pct
            b = c.buy_eth_out(u, cn.close)
            cash -= u + c.gas_usd_per_swap
            eth += b
        elif eth > 0 and sc <= cfg.exit_threshold:
            sold = eth*cfg.tranche_pct
            cash += c.sell_usdc_out(sold, cn.close) - c.gas_usd_per_swap
            eth -= sold
    f = cash + eth*candles[-1].close
    print(f"Start: ${cfg.initial_cash:.2f} | End: ${f:.2f} | ETH: {eth:.4f} | ROI: {(f/cfg.initial_cash-1)*100:+.2f}% | HODL: {(candles[-1].close/candles[200].close-1)*100:+.2f}%")

async def main():
    backtest(await fetch(2000))
if __name__ == "__main__":
    asyncio.run(main())
