"""Mean Reversion (Bollinger Bands) Parameter Sweep Backtest.

Loads 90-day 5-minute ETH/USDC data and tests parameter combinations:
- bb_period: [10, 20, 30, 50]
- bb_std_mult: [1.5, 2.0, 2.5, 3.0]
- exit_at_middle: [True, False]
- rsi_confirmation: [True, False]
- stop_loss_pct: [1.5, 2.0, 3.0]
- min_band_width_pct: [0.5, 1.0, 2.0]

Prints top 10 results by total_return_pct and top 5 by Sharpe ratio.
Saves full results to logs/mean_reversion_results.csv.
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

from src.mean_reversion.backtest import (
    MeanRevConfig,
    MeanRevMetrics,
    load_candles_from_csv,
    run_backtest,
)


# ── Configuration ─────────────────────────────────────────────────────────

DATA_PATH = project_root / "logs" / "data" / "ethusdc_5m_90d.csv"
OUTPUT_PATH = project_root / "logs" / "mean_reversion_results.csv"

# Parameter grid
BB_PERIOD_VALUES = [10, 20, 30, 50]
BB_STD_MULT_VALUES = [1.5, 2.0, 2.5, 3.0]
EXIT_AT_MIDDLE_VALUES = [True, False]
RSI_CONFIRMATION_VALUES = [True, False]
STOP_LOSS_PCT_VALUES = [1.5, 2.0, 3.0]
MIN_BAND_WIDTH_PCT_VALUES = [0.5, 1.0, 2.0]


# ── Helpers ───────────────────────────────────────────────────────────────


def format_pf(pf: float) -> str:
    """Format profit factor for display."""
    if pf == float("inf"):
        return "∞"
    return f"{pf:.2f}"


def print_separator(width: int = 130) -> None:
    print("=" * width)


def print_result_row(
    rank: int,
    result: dict,
) -> str:
    """Format and print a single result row."""
    pf = format_pf(result["profit_factor"])
    rsi_str = "Y" if result["rsi_confirmation"] else "N"
    exit_str = "mid" if result["exit_at_middle"] else "opp"
    row = (
        f"{rank:>3} | "
        f"BB({result['bb_period']:>2},{result['bb_std_mult']:.1f}) | "
        f"Exit={exit_str:<3} | RSI={rsi_str} | "
        f"SL={result['stop_loss_pct']:.1f}% | "
        f"BW>={result['min_band_width_pct']:.1f}% | "
        f"Trades={result['total_trades']:>4} | "
        f"WR={result['win_rate']:>5.1f}% | "
        f"Return={result['total_return_pct']:>8.2f}% | "
        f"MaxDD={result['max_drawdown_pct']:>6.2f}% | "
        f"PF={pf:>6} | "
        f"Sharpe={result['sharpe_ratio']:>7.3f} | "
        f"AvgDur={result['avg_trade_duration_candles']:>5.0f}"
    )
    print(row)
    return row


# ── Main ──────────────────────────────────────────────────────────────────


def main() -> None:
    print("=" * 70)
    print("  MEAN REVERSION (BOLLINGER BANDS) — PARAMETER SWEEP BACKTEST")
    print("=" * 70)
    print(f"\nData: {DATA_PATH}")

    # Load data
    print("Loading candles...")
    candles = load_candles_from_csv(str(DATA_PATH))
    n_candles = len(candles)
    n_days = n_candles / 288.0
    print(f"Loaded {n_candles} candles ({n_days:.1f} days)")

    # Generate parameter combinations
    combos = list(itertools.product(
        BB_PERIOD_VALUES,
        BB_STD_MULT_VALUES,
        EXIT_AT_MIDDLE_VALUES,
        RSI_CONFIRMATION_VALUES,
        STOP_LOSS_PCT_VALUES,
        MIN_BAND_WIDTH_PCT_VALUES,
    ))
    total = len(combos)
    print(f"\nTesting {total} parameter combinations...")
    print()

    results: list[dict] = []
    start_time = time.time()

    for idx, (bb_period, bb_std_mult, exit_mid, rsi_conf, sl_pct, bw_pct) in enumerate(combos, 1):
        if idx % 100 == 0 or idx == 1:
            elapsed = time.time() - start_time
            rate = idx / elapsed if elapsed > 0 else 0
            eta = (total - idx) / rate if rate > 0 else 0
            print(
                f"  [{idx}/{total}] "
                f"elapsed={elapsed:.0f}s, rate={rate:.1f}/s, ETA={eta:.0f}s"
            )

        config = MeanRevConfig(
            bb_period=bb_period,
            bb_std_mult=bb_std_mult,
            exit_at_middle=exit_mid,
            exit_at_opposite=not exit_mid,  # if not middle, use opposite band
            rsi_confirmation=rsi_conf,
            stop_loss_pct=sl_pct,
            min_band_width_pct=bw_pct,
        )

        try:
            metrics = run_backtest(candles, config)
        except ValueError:
            continue

        results.append({
            "bb_period": bb_period,
            "bb_std_mult": bb_std_mult,
            "exit_at_middle": exit_mid,
            "rsi_confirmation": rsi_conf,
            "stop_loss_pct": sl_pct,
            "min_band_width_pct": bw_pct,
            "total_trades": metrics.total_trades,
            "win_rate": metrics.win_rate,
            "total_return_pct": metrics.total_return_pct,
            "max_drawdown_pct": metrics.max_drawdown_pct,
            "profit_factor": metrics.profit_factor,
            "sharpe_ratio": metrics.sharpe_ratio,
            "avg_trade_duration_candles": metrics.avg_trade_duration_candles,
            "avg_trades_per_day": metrics.avg_trades_per_day,
            "total_fees_pct": metrics.total_fees_pct,
        })

    elapsed = time.time() - start_time
    print(f"\nCompleted {len(results)} runs in {elapsed:.1f}s")

    if not results:
        print("No valid results! Check data and parameters.")
        return

    # ── Top 10 by Total Return ────────────────────────────────────────
    results_by_return = sorted(results, key=lambda r: r["total_return_pct"], reverse=True)

    print("\n")
    print_separator()
    print("  TOP 10 BY TOTAL RETURN")
    print_separator()
    for i, r in enumerate(results_by_return[:10], 1):
        print_result_row(i, r)

    # ── Top 5 by Sharpe Ratio ─────────────────────────────────────────
    # Filter out configs with < 5 trades for meaningful Sharpe
    results_with_trades = [r for r in results if r["total_trades"] >= 5]
    results_by_sharpe = sorted(
        results_with_trades, key=lambda r: r["sharpe_ratio"], reverse=True
    )

    print("\n")
    print_separator()
    print("  TOP 5 BY SHARPE RATIO (min 5 trades)")
    print_separator()
    for i, r in enumerate(results_by_sharpe[:5], 1):
        print_result_row(i, r)

    # ── Detailed metrics for best config ──────────────────────────────
    best = results_by_return[0]
    print("\n")
    print_separator()
    print("  BEST CONFIG — DETAILED METRICS")
    print_separator()
    print(f"  Configuration:")
    print(f"    BB Period:          {best['bb_period']}")
    print(f"    BB Std Mult:        {best['bb_std_mult']}")
    print(f"    Exit at Middle:     {best['exit_at_middle']}")
    print(f"    RSI Confirmation:   {best['rsi_confirmation']}")
    print(f"    Stop Loss:          {best['stop_loss_pct']}%")
    print(f"    Min Band Width:     {best['min_band_width_pct']}%")
    print()
    print(f"  Performance:")
    print(f"    Total Trades:       {best['total_trades']}")
    print(f"    Win Rate:           {best['win_rate']:.1f}%")
    print(f"    Total Return:       {best['total_return_pct']:.2f}%")
    print(f"    Max Drawdown:       {best['max_drawdown_pct']:.2f}%")
    print(f"    Profit Factor:      {format_pf(best['profit_factor'])}")
    print(f"    Sharpe Ratio:       {best['sharpe_ratio']:.3f}")
    print(f"    Avg Duration:       {best['avg_trade_duration_candles']:.0f} candles "
          f"({best['avg_trade_duration_candles'] * 5 / 60:.1f} hours)")
    print(f"    Trades/Day:         {best['avg_trades_per_day']:.2f}")
    print(f"    Total Fees:         {best['total_fees_pct']:.2f}%")
    print(f"    Return/MaxDD:       {best['total_return_pct'] / max(best['max_drawdown_pct'], 0.01):.2f}")

    # ── Save results to CSV ───────────────────────────────────────────
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)

    fieldnames = [
        "bb_period", "bb_std_mult", "exit_at_middle", "rsi_confirmation",
        "stop_loss_pct", "min_band_width_pct",
        "total_trades", "win_rate", "total_return_pct", "max_drawdown_pct",
        "profit_factor", "sharpe_ratio", "avg_trade_duration_candles",
        "avg_trades_per_day", "total_fees_pct",
    ]

    with open(OUTPUT_PATH, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(results)

    print(f"\n  Results saved to: {OUTPUT_PATH}")
    print(f"  Total rows: {len(results)}")
    print()


if __name__ == "__main__":
    main()
