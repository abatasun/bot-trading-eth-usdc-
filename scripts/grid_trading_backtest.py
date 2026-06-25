"""Grid Trading Backtest — parameter sweep and comparison.

Loads 90-day 5-minute ETH/USDC data and tests multiple grid configurations:
- Fixed grid: grid_size 0.5%, 1.0%, 1.5%, 2.0%
- Dynamic grid: atr_mult 0.3, 0.5, 0.7, 1.0
- num_grids: 5, 10, 15, 20
- order_size_pct: 0.03, 0.05, 0.10

Prints top 10 results sorted by total_return_pct.
Runs the best config and prints detailed metrics.
Saves results to logs/grid_trading_results.csv.
"""

from __future__ import annotations

import csv
import itertools
import sys
import time
from dataclasses import asdict
from pathlib import Path

# Add project root to path
project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

from src.grid_trading.backtest import (
    GridConfig,
    GridMetrics,
    load_candles_from_csv,
    run_grid_backtest,
)


# ── Configuration ─────────────────────────────────────────────────────────

DATA_PATH = project_root / "logs" / "data" / "ethusdc_5m_90d.csv"
OUTPUT_PATH = project_root / "logs" / "grid_trading_results.csv"

# Parameter ranges
GRID_SIZE_VALUES = [0.5, 1.0, 1.5, 2.0]
ATR_MULT_VALUES = [0.3, 0.5, 0.7, 1.0]
NUM_GRIDS_VALUES = [5, 10, 15, 20]
ORDER_SIZE_VALUES = [0.03, 0.05, 0.10]


# ── Helpers ───────────────────────────────────────────────────────────────


def format_metrics_row(rank: int, config: GridConfig, metrics: GridMetrics) -> str:
    """Format a single result row for console output."""
    grid_type = "dynamic" if config.dynamic_grid else "fixed"
    size_str = f"ATR*{config.atr_mult}" if config.dynamic_grid else f"{config.grid_size_pct:.1f}%"
    pf = "∞" if metrics.profit_factor == float("inf") else f"{metrics.profit_factor:.2f}"
    return (
        f"{rank:>3} | {grid_type:<7} | {size_str:<8} | {config.num_grids:>5} | "
        f"{config.order_size_pct:>5.0%} | {metrics.total_trades:>5} | "
        f"{metrics.total_return_pct:>8.2f}% | {metrics.max_drawdown_pct:>6.2f}% | "
        f"{pf:>6} | {metrics.sharpe_ratio:>7.3f} | "
        f"{metrics.avg_trades_per_day:>5.1f} | {metrics.total_fees_pct:>5.2f}%"
    )


def print_table_header() -> None:
    """Print the results table header."""
    header = (
        f"{'#':>3} | {'Type':<7} | {'Size':<8} | {'Grids':>5} | "
        f"{'OrdSz':>5} | {'Trades':>5} | "
        f"{'Return':>9} | {'MaxDD':>7} | {'PF':>6} | {'Sharpe':>7} | "
        f"{'T/Day':>5} | {'Fees':>6}"
    )
    print("\n" + "=" * len(header))
    print(header)
    print("-" * len(header))


def print_detailed_metrics(config: GridConfig, metrics: GridMetrics) -> None:
    """Print detailed metrics for a single configuration."""
    grid_type = "Dynamic (ATR-based)" if config.dynamic_grid else "Fixed"
    print("\n" + "=" * 60)
    print("  BEST CONFIGURATION — Detailed Metrics")
    print("=" * 60)
    print(f"\n  Grid Type:          {grid_type}")
    if config.dynamic_grid:
        print(f"  ATR Period:         {config.atr_period}")
        print(f"  ATR Multiplier:     {config.atr_mult}")
    else:
        print(f"  Grid Size:          {config.grid_size_pct:.2f}%")
    print(f"  Num Grids:          {config.num_grids} (above + below)")
    print(f"  Order Size:         {config.order_size_pct:.0%} of equity")
    print(f"  Max Position:       {config.max_position_pct:.0%}")
    print(f"  Rebalance Thresh:   {config.rebalance_threshold_pct:.1f}%")
    print(f"  Fee:                {config.fee_pct:.2%}")
    print(f"  Slippage:           {config.slippage_pct:.2%}")
    print(f"  Initial Capital:    ${config.initial_usdc:,.0f}")
    print()
    print(f"  ── Performance ──────────────────────────────────")
    print(f"  Total Return:       {metrics.total_return_pct:+.2f}%")
    print(f"  Max Drawdown:       {metrics.max_drawdown_pct:.2f}%")
    pf = "∞" if metrics.profit_factor == float("inf") else f"{metrics.profit_factor:.3f}"
    print(f"  Profit Factor:      {pf}")
    print(f"  Sharpe Ratio:       {metrics.sharpe_ratio:.3f}")
    print()
    print(f"  ── Trade Statistics ─────────────────────────────")
    print(f"  Total Trades:       {metrics.total_trades}")
    print(f"  Buy Trades:         {metrics.buy_trades}")
    print(f"  Sell Trades:        {metrics.sell_trades}")
    print(f"  Avg Trades/Day:     {metrics.avg_trades_per_day:.1f}")
    print(f"  Total Fees Paid:    {metrics.total_fees_pct:.2f}% of initial")
    print("=" * 60)


# ── Main ──────────────────────────────────────────────────────────────────


def main() -> None:
    print("=" * 60)
    print("  GRID TRADING BACKTEST — ETH/USDC 90-Day")
    print("=" * 60)

    print(f"\nLoading data from: {DATA_PATH}")
    candles = load_candles_from_csv(str(DATA_PATH))
    print(f"Loaded {len(candles)} candles ({len(candles)/288:.1f} days)")
    print(f"Price range: ${min(c.close for c in candles):,.2f} - "
          f"${max(c.close for c in candles):,.2f}")

    # ── Phase 1: Fixed Grid Sweep ─────────────────────────────────────
    print("\n\n── Phase 1: Fixed Grid Parameter Sweep ──────────────────")

    fixed_combos = list(itertools.product(
        GRID_SIZE_VALUES, NUM_GRIDS_VALUES, ORDER_SIZE_VALUES
    ))
    total_fixed = len(fixed_combos)
    print(f"Testing {total_fixed} fixed grid combinations...")

    results: list[tuple[GridConfig, GridMetrics]] = []
    start_time = time.time()

    for idx, (grid_size, num_grids, order_size) in enumerate(fixed_combos, 1):
        if idx % 20 == 0 or idx == 1:
            elapsed = time.time() - start_time
            rate = idx / elapsed if elapsed > 0 else 0
            eta = (total_fixed - idx) / rate if rate > 0 else 0
            print(f"  [{idx}/{total_fixed}] elapsed={elapsed:.0f}s, "
                  f"rate={rate:.1f}/s, ETA={eta:.0f}s")

        config = GridConfig(
            grid_size_pct=grid_size,
            num_grids=num_grids,
            order_size_pct=order_size,
            dynamic_grid=False,
        )

        try:
            metrics = run_grid_backtest(candles, config)
            results.append((config, metrics))
        except (ValueError, ZeroDivisionError):
            continue

    # ── Phase 2: Dynamic Grid Sweep ───────────────────────────────────
    print("\n\n── Phase 2: Dynamic Grid (ATR-based) Parameter Sweep ────")

    dynamic_combos = list(itertools.product(
        ATR_MULT_VALUES, NUM_GRIDS_VALUES, ORDER_SIZE_VALUES
    ))
    total_dynamic = len(dynamic_combos)
    print(f"Testing {total_dynamic} dynamic grid combinations...")

    start_time2 = time.time()

    for idx, (atr_mult, num_grids, order_size) in enumerate(dynamic_combos, 1):
        if idx % 20 == 0 or idx == 1:
            elapsed = time.time() - start_time2
            rate = idx / elapsed if elapsed > 0 else 0
            eta = (total_dynamic - idx) / rate if rate > 0 else 0
            print(f"  [{idx}/{total_dynamic}] elapsed={elapsed:.0f}s, "
                  f"rate={rate:.1f}/s, ETA={eta:.0f}s")

        config = GridConfig(
            dynamic_grid=True,
            atr_mult=atr_mult,
            num_grids=num_grids,
            order_size_pct=order_size,
        )

        try:
            metrics = run_grid_backtest(candles, config)
            results.append((config, metrics))
        except (ValueError, ZeroDivisionError):
            continue

    total_elapsed = time.time() - start_time
    print(f"\nCompleted {len(results)} runs in {total_elapsed:.1f}s")

    # ── Sort and display top 10 ───────────────────────────────────────
    results.sort(key=lambda x: x[1].total_return_pct, reverse=True)

    print("\n\n── TOP 10 RESULTS (by Total Return) ────────────────────")
    print_table_header()
    for i, (cfg, met) in enumerate(results[:10], 1):
        print(format_metrics_row(i, cfg, met))

    # ── Run best config with detailed output ──────────────────────────
    if results:
        best_config, best_metrics = results[0]
        print_detailed_metrics(best_config, best_metrics)

    # ── Also show top by Sharpe ───────────────────────────────────────
    results_by_sharpe = sorted(results, key=lambda x: x[1].sharpe_ratio, reverse=True)
    print("\n\n── TOP 5 BY SHARPE RATIO ────────────────────────────────")
    print_table_header()
    for i, (cfg, met) in enumerate(results_by_sharpe[:5], 1):
        print(format_metrics_row(i, cfg, met))

    # ── Save all results to CSV ───────────────────────────────────────
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)

    fieldnames = [
        "grid_type", "grid_size_pct", "atr_mult", "num_grids", "order_size_pct",
        "total_trades", "buy_trades", "sell_trades",
        "total_return_pct", "max_drawdown_pct", "profit_factor",
        "sharpe_ratio", "avg_trades_per_day", "total_fees_pct",
    ]

    with open(OUTPUT_PATH, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()

        for cfg, met in results:
            row = {
                "grid_type": "dynamic" if cfg.dynamic_grid else "fixed",
                "grid_size_pct": cfg.grid_size_pct if not cfg.dynamic_grid else "",
                "atr_mult": cfg.atr_mult if cfg.dynamic_grid else "",
                "num_grids": cfg.num_grids,
                "order_size_pct": cfg.order_size_pct,
                "total_trades": met.total_trades,
                "buy_trades": met.buy_trades,
                "sell_trades": met.sell_trades,
                "total_return_pct": met.total_return_pct,
                "max_drawdown_pct": met.max_drawdown_pct,
                "profit_factor": met.profit_factor,
                "sharpe_ratio": met.sharpe_ratio,
                "avg_trades_per_day": met.avg_trades_per_day,
                "total_fees_pct": met.total_fees_pct,
            }
            writer.writerow(row)

    print(f"\n\nResults saved to: {OUTPUT_PATH}")
    print(f"Total configurations tested: {len(results)}")


if __name__ == "__main__":
    main()
