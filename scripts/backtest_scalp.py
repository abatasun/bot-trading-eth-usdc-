"""Backtest scalp accumulator on 5m data."""
import sys
sys.path.insert(0, ".")
import asyncio
import aiohttp
from src.accumulator_scalp.backtest import run_backtest
from src.config import load_settings
from src.data.ohlcv import OHLCVClient


async def main():
    s = load_settings()
    async with aiohttp.ClientSession() as session:
        client = OHLCVClient(session, s.pool_address, s.ohlcv_provider, s.dexscreener_pair_url)
        print("Fetching 5m candles (1468 bars = ~5 days)...")
        candles = await client.get_5m(limit=1468)

    print(f"Got {len(candles)} candles | {candles[0].close:.0f} -> {candles[-1].close:.0f}")
    print()

    res = run_backtest(s, candles, initial_eth=1.5, initial_usdc=1000)
    print(res.summary())


if __name__ == "__main__":
    asyncio.run(main())
