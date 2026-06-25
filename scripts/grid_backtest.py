"""Grid Bot Backtest"""
from __future__ import annotations
import argparse
import asyncio
from pathlib import Path
from typing import List
import aiohttp
from src.backtest.costs import CostModel
from src.config import load_settings
from src.data.ohlcv import OHLCVClient
from src.data.regime_detector import MarketRegime, detect_regime
from src.grid_trading.runner import GridRunnerOptions, _build_grid, _mirror_level

class FakeState:
    def __init__(self, eth, usdc):
        self.center_price = 0.0
        self.levels = []
        self.eth_balance = eth
        self.usdc_balance = usdc
        self.total_trades = 0
        self.total_profit_usdc = 0.0
        self.is_active = False
        self.emergency_stopped = False
        self.eth_total_cost = 0.0
    def equity_usd(self, price):
        return self.eth_balance * price + self.usdc_balance

async def fetch(limit=2000):
    settings = load_settings()
    async with aiohttp.ClientSession() as session:
        client = OHLCVClient(session, settings.pool_address, settings.ohlcv_provider, settings.dexscreener_pair_url)
        c5m = await client.get("5m", limit=limit)
        c4h = await client.get("4h", limit=max(250, limit // 4))
    return c5m, c4h

def regime_at(c4h, ts):
    c = [x for x in c4h if x.ts <= ts]
    return detect_regime(c) if len(c) >= 210 else None

def backtest(c5m, c4h, opts):
    costs = CostModel.default()
    s = FakeState(opts.start_eth, opts.start_usdc)
    eq_curve = []
    buys = sells = 0
    for i, candle in enumerate(c5m):
        px = float(candle.close)
        ts = float(candle.ts)
        reg = regime_at(c4h, ts)
        active = reg in (MarketRegime.RANGING, MarketRegime.WEAK_BEAR)
        if active and not s.is_active:
            s.is_active = True
            s.center_price = px
            s.levels = _build_grid(px, opts.grid_size_pct, opts.num_grids)
        elif not active and s.is_active:
            s.is_active = False
        if not s.is_active:
            eq_curve.append((ts, s.equity_usd(px), px))
            continue
        if s.center_price > 0 and abs(px - s.center_price) / s.center_price * 100 > 5:
            s.center_price = px
            s.levels = _build_grid(px, opts.grid_size_pct, opts.num_grids)
        if s.emergency_stopped or s.center_price <= 0:
            eq_curve.append((ts, s.equity_usd(px), px))
            continue
        if abs(px - s.center_price) / s.center_price * 100 > opts.emergency_stop_pct:
            s.emergency_stopped = True
            s.is_active = False
            eq_curve.append((ts, s.equity_usd(px), px))
            continue
        eqv = s.equity_usd(px) or 0.001
        order_usd = eqv * opts.order_size_pct
        eth_pct = (s.eth_balance * px / eqv * 100) if eqv > 0 else 0
        for lv in list(s.levels):
            if lv.filled:
                continue
            if lv.side == "buy" and px <= lv.price and s.usdc_balance >= order_usd:
                eth_amt = costs.buy_eth_out(order_usd, px)
                if eth_amt > 0:
                    gas = costs.gas_usd_per_swap
                    s.usdc_balance -= (order_usd + gas)
                    s.eth_balance += eth_amt
                    s.eth_total_cost += order_usd + gas
                    lv.filled = True
                    s.total_trades += 1
                    buys += 1
                    _mirror_level(s, px, "buy", opts.grid_size_pct)
            elif lv.side == "sell" and px >= lv.price:
                eth_sell = order_usd / px
                if s.eth_balance >= eth_sell and eth_pct <= opts.inventory_cap_pct:
                    proceeds = costs.sell_usdc_out(eth_sell, px)
                    gas = costs.gas_usd_per_swap
                    if proceeds > gas and s.eth_balance > 0:
                        cb = s.eth_total_cost / s.eth_balance
                        profit = (px - cb) * eth_sell
                        s.eth_total_cost -= cb * eth_sell
                        if s.eth_total_cost < 0: s.eth_total_cost = 0
                        s.eth_balance -= eth_sell
                        s.usdc_balance += proceeds - gas
                        lv.filled = True
                        s.total_trades += 1
                        s.total_profit_usdc += profit
                        sells += 1
                        _mirror_level(s, px, "sell", opts.grid_size_pct)
        eq_curve.append((ts, s.equity_usd(px), px))
    return s, eq_curve, buys, sells

def report(s, eq_curve, start_eq):
    if not eq_curve:
        print("No data")
        return
    eqs = [e for _, e, _ in eq_curve]
    pxs = [p for _, _, p in eq_curve]
    feq, fpx = eqs[-1], pxs[-1]
    roi = (feq / start_eq - 1) * 100 if start_eq > 0 else 0
    bh = start_eq / pxs[0] * fpx if pxs else 0
    bh_roi = (bh / start_eq - 1) * 100 if start_eq > 0 else 0
    mx = max(eqs)
    mn = min(eqs)
    peak = eqs[0]
    mdd = 0
    for e in eqs:
        if e > peak:
            peak = e
        dd = (peak - e) / peak * 100 if peak > 0 else 0
        if dd > mdd:
            mdd = dd
    print("\n" + "=" * 60)
    print("  GRID BOT BACKTEST")
    print("=" * 60)
    print(f"  Start     : ${start_eq:>10,.2f}")
    print(f"  End       : ${feq:>10,.2f}")
    print(f"  ROI       : {roi:>+9.2f}%")
    print(f"  HODL ROI  : {bh_roi:>+9.2f}%")
    print(f"  vs HODL   : {(roi-bh_roi):>+9.2f}%")
    print(f"  Max DD    : {mdd:>9.2f}%")
    print(f"  ETH final : {s.eth_balance:>10.4f}")
    print(f"  USDC final: ${s.usdc_balance:>10,.2f}")
    print(f"  Trades    : {s.total_trades}")
    print(f"  Profit    : ${s.total_profit_usdc:>+10,.2f}")
    print(f"  Emergency : {'YA' if s.emergency_stopped else 'Tidak'}")
    print("=" * 60)

async def main():
    p = argparse.ArgumentParser()
    p.add_argument("--usdc", type=float, default=6000)
    p.add_argument("--eth", type=float, default=0)
    p.add_argument("--grid-pct", type=float, default=2.0)
    p.add_argument("--grids", type=int, default=6)
    p.add_argument("--order-size-pct", type=float, default=0.15)
    p.add_argument("--inventory-cap", type=float, default=60.0)
    p.add_argument("--emergency-stop-pct", type=float, default=15.0)
    p.add_argument("--limit", type=int, default=2000)
    a = p.parse_args()
    opts = GridRunnerOptions(
        state_path=Path("x"), log_path=Path("x"), poll_seconds=300,
        grid_size_pct=a.grid_pct, num_grids=a.grids,
        order_size_pct=a.order_size_pct, start_eth=a.eth, start_usdc=a.usdc,
        inventory_cap_pct=a.inventory_cap, emergency_stop_pct=a.emergency_stop_pct,
    )
    print(f"Fetching {a.limit} 5m candles...")
    c5m, c4h = await fetch(a.limit)
    if not c5m or len(c5m) < 10 or not c4h or len(c4h) < 210:
        print("Insufficient data")
        return
    print(f"Data OK: {len(c5m)} 5m bars, {len(c4h)} 4H bars")
    s, eq, b, sel = backtest(c5m, c4h, opts)
    report(s, eq, a.eth * c5m[0].close + a.usdc)

if __name__ == "__main__":
    asyncio.run(main())
