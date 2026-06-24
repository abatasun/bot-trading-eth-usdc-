"""RSI Extreme Backtest - Alert Daemon vs Fast Alert"""
import asyncio, aiohttp, numpy as np
from src.config import load_settings
from src.data.ohlcv import OHLCVClient
from src.indicators.technical import rsi
from src.backtest.costs import CostModel
async def main():
    s = load_settings()
    costs = CostModel.default()
    async with aiohttp.ClientSession() as session:
        cl = OHLCVClient(session, s.pool_address, s.ohlcv_provider, s.dexscreener_pair_url)
        cs = await cl.get("1h", 2000)
    cash, eth, eq_list = 6000.0, 0.0, []
    for i in range(50, len(cs)):
        r = float(rsi(np.array([c.close for c in cs[i-50:i+1]]), 14)[-1])
        eq = cash + eth * cs[i].close
        eq_list.append(eq)
        if np.isnan(r): continue
        if r <= 20 and cash > 100: eth = costs.buy_eth_out(cash, cs[i].close); cash = 0
        elif eth > 0 and r >= 80: cash = costs.sell_usdc_out(eth, cs[i].close); eth = 0
    f = cash + eth * cs[-1].close
    m = max(eq_list)
    print(f"AlertDaemon 1H RSI<=20|80 | End:${f:.2f} | ROI:{(f/6000-1)*100:+.2f}% | DD:{(m-f)/m*100:.2f}%")
    async with aiohttp.ClientSession() as session2:
        cl2 = OHLCVClient(session2, s.pool_address, s.ohlcv_provider, s.dexscreener_pair_url)
        cs2 = await cl2.get("1h", 2000)
    cash2, eth2, eq_list2 = 6000.0, 0.0, []
    for i in range(50, len(cs2)):
        r2 = float(rsi(np.array([c.close for c in cs2[i-50:i+1]]), 14)[-1])
        eq2 = cash2 + eth2 * cs2[i].close
        eq_list2.append(eq2)
        if np.isnan(r2): continue
        if r2 <= 25 and cash2 > 100: eth2 = costs.buy_eth_out(cash2, cs2[i].close); cash2 = 0
        elif eth2 > 0 and r2 >= 75: cash2 = costs.sell_usdc_out(eth2, cs2[i].close); eth2 = 0
    f2 = cash2 + eth2 * cs2[-1].close
    m2 = max(eq_list2)
    print(f"FastAlert 1H RSI<=25|75 | End:${f2:.2f} | ROI:{(f2/6000-1)*100:+.2f}% | DD:{(m2-f2)/m2*100:.2f}%")
asyncio.run(main())
