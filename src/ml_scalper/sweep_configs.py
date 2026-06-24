"""Quick hyperparameter sweep for ML Scalper config.
Run: python -m src.ml_scalper.sweep_configs
"""
from __future__ import annotations

import asyncio
import sys
from typing import List, Tuple

import aiohttp
from src.models import Candle
from src.ml_scalper.config import load_ml_scalp_settings


def _ts(v: str) -> int:
    """Parse Binance kline timestamp string to int ms."""
    return int(v)


async def fetch_binance_5m(days: int = 60) -> List:
    """Fetch historical 5m candles from Binance (with pagination)."""
    import time
    symbol = "ETHUSDC"
    interval = "5m"
    limit = 1000
    end_ts = int(time.time() * 1000)
    start_ts = end_ts - days * 24 * 3600 * 1000

    all_candles = []
    current_start = start_ts
    print(f"Fetching {days} days of 5m ETHUSDC data from Binance...")

    async with aiohttp.ClientSession() as session:
        while current_start < end_ts:
            url = (
                f"https://api.binance.com/api/v3/klines"
                f"?symbol={symbol}&interval={interval}&limit={limit}"
                f"&startTime={current_start}&endTime={end_ts}"
            )
            async with session.get(url) as resp:
                if resp.status != 200:
                    print(f"Binance API error: {resp.status}")
                    break
                data = await resp.json()
            if not data:
                break
            for row in data:
                c = Candle(
                    ts=int(row[0]) // 1000,
                    open=float(row[1]),
                    high=float(row[2]),
                    low=float(row[3]),
                    close=float(row[4]),
                    volume=float(row[5]),
                )
                if c.high >= c.low > 0 and c.close > 0:
                    all_candles.append(c)
            last_ts_ms = int(data[-1][0])
            current_start = last_ts_ms + 1
            if len(all_candles) % 5000 == 0:
                print(f"  ... {len(all_candles)} candles fetched")

    return all_candles


def _format_result(r) -> str:
    return (
        f"ret={r.total_return_pct:+.2f}% win={r.win_rate:.1f}% pf={r.profit_factor:.2f} "
        f"dd={r.max_drawdown_pct:.1f}% sharpe={r.sharpe_ratio:.2f} "
        f"trades={r.total_trades} conf={r.avg_confidence:.3f}"
    )


def run() -> None:
    from src.ml_scalper.backtest import BacktestConfig, run_backtest
    from src.ml_scalper.policy import MLScalpPolicyConfig

    settings = load_ml_scalp_settings()

    print("Fetching 90 days data...")
    candles = asyncio.run(fetch_binance_5m(days=90))
    print(f"Got {len(candles)} candles\n")

    # ── Sweep 1: confidence_threshold ────────────────────────────────
    print("=" * 72)
    print("SWEEP 1: confidence_threshold")
    print("=" * 72)
    best_ret = -999.0
    best_cfg = None

    for thresh in [0.30, 0.35, 0.38, 0.40, 0.45, 0.50, 0.55]:
        cfg = BacktestConfig(
            lookahead_bars=settings.lookahead_bars,
            min_move_pct=settings.min_move_pct,
            confidence_threshold=thresh,
            cooldown_minutes=settings.cooldown_minutes,
            max_trades_per_day=settings.max_trades_per_day,
            min_edge_vs_cost_mult=settings.min_edge_vs_cost_mult,
            buy_tranche_pct=settings.buy_tranche_pct,
            sell_tranche_pct=settings.sell_tranche_pct,
            initial_usdc=10000.0,
            train_window_bars=min(20000, len(candles) // 3),
            test_window_bars=min(4000, len(candles) // 6),
        )
        result = run_backtest(candles, cfg)
        line = f"  thr={thresh:.2f}  ->  {_format_result(result)}"
        print(line)
        if not result.error and result.total_return_pct > best_ret:
            best_ret = result.total_return_pct
            best_cfg = (thresh, result)

    if best_cfg:
        th, r = best_cfg
        print(f"\n  BEST: threshold={th:.2f} ({_format_result(r)})")

    # ── Sweep 2: cooldown (at best threshold) ────────────────────────
    print("\n" + "=" * 72)
    print("SWEEP 2: cooldown_minutes (at best threshold)")
    print("=" * 72)
    best_ret = -999.0
    best_cfg2 = None

    for cd in [5, 10, 15, 20, 30]:
        cfg = BacktestConfig(
            lookahead_bars=settings.lookahead_bars,
            min_move_pct=settings.min_move_pct,
            confidence_threshold=th,
            cooldown_minutes=cd,
            max_trades_per_day=settings.max_trades_per_day,
            min_edge_vs_cost_mult=settings.min_edge_vs_cost_mult,
            buy_tranche_pct=settings.buy_tranche_pct,
            sell_tranche_pct=settings.sell_tranche_pct,
            initial_usdc=10000.0,
            train_window_bars=min(20000, len(candles) // 3),
            test_window_bars=min(4000, len(candles) // 6),
        )
        result = run_backtest(candles, cfg)
        line = f"  cd={cd:2d}m  ->  {_format_result(result)}"
        print(line)
        if not result.error and result.total_return_pct > best_ret:
            best_ret = result.total_return_pct
            best_cfg2 = (cd, result)

    if best_cfg2:
        cd, r = best_cfg2
        print(f"\n  BEST: cooldown={cd}m ({_format_result(r)})")

    # ── Sweep 3: max_trades_per_day ──────────────────────────────────
    print("\n" + "=" * 72)
    print("SWEEP 3: max_trades_per_day")
    print("=" * 72)

    for mtd in [5, 8, 10, 15]:
        cfg = BacktestConfig(
            lookahead_bars=settings.lookahead_bars,
            min_move_pct=settings.min_move_pct,
            confidence_threshold=th,
            cooldown_minutes=cd,
            max_trades_per_day=mtd,
            min_edge_vs_cost_mult=settings.min_edge_vs_cost_mult,
            buy_tranche_pct=settings.buy_tranche_pct,
            sell_tranche_pct=settings.sell_tranche_pct,
            initial_usdc=10000.0,
            train_window_bars=min(20000, len(candles) // 3),
            test_window_bars=min(4000, len(candles) // 6),
        )
        result = run_backtest(candles, cfg)
        line = f"  mtd={mtd:2d}  ->  {_format_result(result)}"
        print(line)

    # ── Sweep 4: tranche size ───────────────────────────────────────
    print("\n" + "=" * 72)
    print("SWEEP 4: buy/sell tranche %")
    print("=" * 72)

    for bp in [0.15, 0.20, 0.25, 0.30]:
        sp = bp
        cfg = BacktestConfig(
            lookahead_bars=settings.lookahead_bars,
            min_move_pct=settings.min_move_pct,
            confidence_threshold=th,
            cooldown_minutes=cd,
            max_trades_per_day=mtd,
            min_edge_vs_cost_mult=settings.min_edge_vs_cost_mult,
            buy_tranche_pct=bp,
            sell_tranche_pct=sp,
            initial_usdc=10000.0,
            train_window_bars=min(20000, len(candles) // 3),
            test_window_bars=min(4000, len(candles) // 6),
        )
        result = run_backtest(candles, cfg)
        line = f"  tr={bp:.2f}  ->  {_format_result(result)}"
        print(line)


if __name__ == "__main__":
    run()
