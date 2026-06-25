"""Backtest grid trading on 5m data."""
import sys
sys.path.insert(0, ".")
import asyncio
import aiohttp
from src.grid_trading.backtest import run_grid_backtest, GridConfig
from src.config import load_settings
from src.data.ohlcv import OHLCVClient


async def main():
    s = load_settings()
    async with aiohttp.ClientSession() as session:
        client = OHLCVClient(session, s.pool_address, s.ohlcv_provider, s.dexscreener_pair_url)
        print("Fetching 5m candles...")
        candles = await client.get_5m(limit=1468)

    print(f"Got {len(candles)} candles | ${candles[0].close:.0f} -> ${candles[-1].close:.0f}")
    price_range = (max(c.high for c in candles) - min(c.low for c in candles))
    avg_price = sum(c.close for c in candles) / len(candles)
    print(f"Range: ${price_range:.0f} ({price_range/avg_price*100:.1f}%)")
    print()

    configs = [
        ("Grid 0.5% x 10", GridConfig(grid_size_pct=0.5, num_grids=10, initial_usdc=3000)),
        ("Grid 1.0% x 10", GridConfig(grid_size_pct=1.0, num_grids=10, initial_usdc=3000)),
        ("Grid 1.5% x 8", GridConfig(grid_size_pct=1.5, num_grids=8, initial_usdc=3000)),
        ("Grid 0.5% dynamic", GridConfig(grid_size_pct=0.5, num_grids=10, dynamic_grid=True, initial_usdc=3000)),
        ("Grid 1.0% dynamic", GridConfig(grid_size_pct=1.0, num_grids=10, dynamic_grid=True, initial_usdc=3000)),
    ]

    print(f"{'Config':<22} {'Trades':>6} {'Return%':>8} {'MaxDD%':>7} {'PF':>6} {'Trades/day':>10}")
    print("-" * 65)
    for name, cfg in configs:
        res = run_grid_backtest(candles, cfg)
        pf = f"{res.profit_factor:.2f}" if res.profit_factor < 999 else "inf"
        print(f"  {name:<20} {res.total_trades:>6} {res.total_return_pct:>+8.2f} "
              f"{res.max_drawdown_pct:>7.2f} {pf:>6} {res.avg_trades_per_day:>10.1f}")

    print()


if __name__ == "__main__":
    asyncio.run(main())
