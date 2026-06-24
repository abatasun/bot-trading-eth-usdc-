"""Breakout Hunter Backtest"""
import asyncio
import aiohttp
from src.config import load_settings
from src.data.ohlcv import OHLCVClient
from src.breakout_hunter.config import BreakoutHunterConfig
from src.breakout_hunter.analyzer import BreakoutAnalyzer
from src.backtest.costs import CostModel

async def fetch(limit=2000):
    s = load_settings()
    async with aiohttp.ClientSession() as session:
        c = OHLCVClient(session, s.pool_address, s.ohlcv_provider, s.dexscreener_pair_url)
        return await c.get("1h", limit=limit)

def backtest(candles):
    cfg = BreakoutHunterConfig()
    a = BreakoutAnalyzer()
    c = CostModel.default()
    eq, eth, pos, last, trades = cfg.capital_usd, 0.0, None, -999, 0
    for i, cn in enumerate(candles[50:], 50):
        w = candles[i-50:i+1]
        if not pos:
            if i - last < 4: continue
            s = a.check_breakout(w)
            if s and s.breakout:
                u = eq * cfg.trade_size_pct
                eth = c.buy_eth_out(u, cn.close)
                eq -= u + c.gas_usd_per_swap
                pos = {'sl':cn.close-cfg.stop_loss_atr_mult*s.atr, 'tp':cn.close*(1+cfg.tp1_pct), 'hw':cn.close, 'ts':cn.close-cfg.trailing_atr_mult*s.atr, 'atr':s.atr, 'tp1':False}
                trades += 1
        else:
            if cn.close <= pos['sl']:
                eq += c.sell_usdc_out(eth, cn.close) - c.gas_usd_per_swap
                eth, pos, last = 0, None, i; trades += 1
            elif not pos['tp1'] and cn.close >= pos['tp']:
                eq += c.sell_usdc_out(eth*0.5, cn.close) - c.gas_usd_per_swap
                eth *= 0.5; pos['tp1'] = True; trades += 1
            elif pos['tp1']:
                if cn.close > pos['hw']:
                    pos['hw'] = cn.close
                    pos['ts'] = cn.close - cfg.trailing_atr_mult*pos['atr']
                if cn.close <= pos['ts']:
                    eq += c.sell_usdc_out(eth, cn.close) - c.gas_usd_per_swap
                    eth, pos, last = 0, None, i; trades += 1
    f = eq + eth*candles[-1].close
    print(f"Start: ${cfg.capital_usd:.2f} | End: ${f:.2f} | Trades: {trades} | ROI: {(f/cfg.capital_usd-1)*100:+.2f}% | HODL: {(candles[-1].close/candles[50].close-1)*100:+.2f}%")

async def main():
    backtest(await fetch(2000))
if __name__ == "__main__":
    asyncio.run(main())
