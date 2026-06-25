"""Show RSI across all timeframes."""
import sys
sys.path.insert(0, ".")
import asyncio, aiohttp, numpy as np
from src.data.ohlcv import OHLCVClient
from src.config import load_settings
from src.indicators.technical import rsi

async def main():
    s = load_settings()
    async with aiohttp.ClientSession() as sess:
        c = OHLCVClient(sess, s.pool_address, s.ohlcv_provider, s.dexscreener_pair_url)
        tfs = [("5m", 100), ("15m", 100), ("30m", 100), ("1h", 100), ("4h", 100)]
        print(f"{'TF':<6} {'RSI(14)':<8} {'Price':<10}")
        print("-" * 28)
        for tf, limit in tfs:
            candles = await c.get(tf, limit=limit)
            if candles:
                closes = np.array([x.close for x in candles], dtype=float)
                r = rsi(closes, 14)
                print(f"{tf:<6} {r[-1]:<8.1f} ${closes[-1]:.2f}")

asyncio.run(main())
