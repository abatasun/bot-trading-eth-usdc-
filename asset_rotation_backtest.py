"""Asset Rotation Multi-Asset Backtest"""
import asyncio, aiohttp, numpy as np, time, logging
from src.asset_rotation.config import ARConfig
from src.asset_rotation.analyzer import analyze_all
from src.asset_rotation.policy import evaluate
from src.asset_rotation.executor import execute
from src.asset_rotation.models import PortfolioState
logging.getLogger("src.asset_rotation.executor").setLevel(logging.ERROR)
async def fetch_binance(session, sym, interval="4h", limit=500):
    url = "https://api.binance.com/api/v3/klines"
    pair = f"{sym.upper()}USDT"
    params = {"symbol": pair, "interval": interval, "limit": limit}
    try:
        async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=30)) as resp:
            data = await resp.json()
            if not data or isinstance(data, dict):
                return None
            return [{"timestamp": int(c[0]) // 1000, "open": float(c[1]), "high": float(c[2]), "low": float(c[3]), "close": float(c[4]), "volume": float(c[5])} for c in data]
    except Exception:
        return None
async def run():
    config = ARConfig()
    assets = config.assets.split(",")
    async with aiohttp.ClientSession() as session:
        raw = await asyncio.gather(*[fetch_binance(session, s, config.interval, 500) for s in assets])
    candles = {}
    for sym, c in zip(assets, raw):
        if c and len(c) >= config.lookback_bars:
            candles[sym] = c
        else:
            print(f"SKIP {sym}: {len(c) if c else 0} bars")
    if len(candles) < 3:
        print("Not enough assets"); return
    min_bars = min(len(c) for c in candles.values())
    print(f"Assets: {len(candles)} | Bars: {min_bars} | TF: {config.interval}")
    state = PortfolioState(cash_usd=config.initial_cash)
    trades = 0
    snap_prices = {}
    _orig = time.time
    for i in range(config.lookback_bars, min_bars):
        now_ts = list(candles.values())[0][i]["timestamp"]
        time.time = lambda _ts=now_ts: float(_ts)
        snap = {sym: candles[sym][:i+1] for sym in candles}
        scores = analyze_all(snap, config)
        prices = {sym: s.price for sym, s in scores.items()}
        snap_prices = prices
        if scores:
            decision = evaluate(scores, state, config, now_ts)
            state = execute(decision, state, prices, config)
            if decision.action != "HOLD":
                trades += 1
    time.time = _orig
    eq = state.cash_usd + sum(state.holdings.get(s, 0) * snap_prices.get(s, 0) for s in state.holdings)
    peak = state.equity_peak_usd if state.equity_peak_usd > 0 else config.initial_cash
    roi = (eq / config.initial_cash - 1) * 100
    dd = ((peak - eq) / peak * 100) if peak > 0 else 0
    print(f"\n=== ASSET ROTATION BACKTEST ===")
    print(f"Assets:  {", ".join(candles.keys())}")
    print(f"Initial: ${config.initial_cash:.2f}")
    print(f"Final:   ${eq:.2f}")
    print(f"ROI:     {roi:+.2f}%")
    print(f"Max DD:  {dd:.2f}%")
    print(f"Trades:  {trades}")
    print(f"Cash:    ${state.cash_usd:.2f}")
    print(f"Holdings: {state.holdings}")
    print(f"\n=== HODL BENCHMARK ===")
    s0 = config.lookback_bars
    for sym in sorted(candles.keys()):
        p0 = candles[sym][s0]["close"]
        p1 = candles[sym][-1]["close"]
        h = (p1 / p0 - 1) * 100
        print(f"{sym:6s} | ${p0:>10.4f} -> ${p1:>10.4f} | ROI: {h:>+7.2f}%")
if __name__ == "__main__":
    asyncio.run(run())
