"""RSI Divergence Parameter Sweep — tests multiple parameter combinations.

Loads 30-day 5-minute data and runs backtest for each combination of:
- lookback_candles: 300, 500, 720, 1000, 1440
- pivot_bars: 3, 5, 7, 10
- cooldown_candles: 6, 12, 18, 24
- pivot_min_separation: 10, 20, 30

Prints top 20 results sorted by total_return_pct descending.
Saves full results to logs/rsi_div_param_sweep.csv.

Second pass: tests top 5 parameter sets with trend/volume filters enabled.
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

from src.rsi_divergence.backtest import (
    BacktestConfig,
    BacktestMetrics,
    load_candles_from_csv,
    run_backtest,
)


# ── Configuration ─────────────────────────────────────────────────────────

DATA_PATH = project_root / "logs" / "data" / "ethusdc_5m_30d.csv"
OUTPUT_PATH = project_root / "logs" / "rsi_div_param_sweep.csv"

LOOKBACK_VALUES = [300, 500, 720, 1000, 1440]
PIVOT_BARS_VALUES = [3, 5, 7, 10]
COOLDOWN_VALUES = [6, 12, 18, 24]
PIVOT_MIN_SEP_VALUES = [10, 20, 30]


# ── Helpers ───────────────────────────────────────────────────────────────


def format_table_row(
    rank: int,
    lookback: int,
    pivot_bars: int,
    cooldown: int,
    pivot_sep: int,
    metrics: BacktestMetrics,
    filters: str = "none",
) -> str:
    """Format a single result row for console output."""
    pf = "∞" if metrics.profit_factor == float("inf") else f"{metrics.profit_factor:.2f}"
    return (
        f"{rank:>3} | {lookback:>5} | {pivot_bars:>4} | {cooldown:>4} | "
        f"{pivot_sep:>4} | {filters:<12} | {metrics.total_trades:>3} | "
        f"{metrics.win_rate:>6.1f}% | {metrics.total_return_pct:>8.2f}% | "
        f"{metrics.max_drawdown_pct:>6.2f}% | {pf:>6} | "
        f"{metrics.sharpe_ratio:>7.3f}"
    )


def print_table_header() -> None:
    """Print the results table header."""
    header = (
        f"{'#':>3} | {'LB':>5} | {'PB':>4} | {'CD':>4} | "
        f"{'Sep':>4} | {'Filters':<12} | {'Trd':>3} | "
        f"{'WinRate':>7} | {'Return':>9} | {'MaxDD':>7} | "
        f"{'PF':>6} | {'Sharpe':>7}"
    )
    print("\n" + "=" * len(header))
    print(header)
    print("-" * len(header))


# ── Main Sweep ────────────────────────────────────────────────────────────


def main() -> None:
    print(f"Loading data from: {DATA_PATH}")
    candles = load_candles_from_csv(str(DATA_PATH))
    print(f"Loaded {len(candles)} candles ({len(candles)/288:.1f} days)")

    # Generate all parameter combinations
    combos = list(itertools.product(
        LOOKBACK_VALUES, PIVOT_BARS_VALUES, COOLDOWN_VALUES, PIVOT_MIN_SEP_VALUES
    ))
    total = len(combos)
    print(f"\nRunning {total} parameter combinations...")

    results: list[dict] = []
    start_time = time.time()

    for idx, (lookback, pivot_bars, cooldown, pivot_sep) in enumerate(combos, 1):
        if idx % 50 == 0 or idx == 1:
            elapsed = time.time() - start_time
            rate = idx / elapsed if elapsed > 0 else 0
            eta = (total - idx) / rate if rate > 0 else 0
            print(
                f"  [{idx}/{total}] "
                f"elapsed={elapsed:.0f}s, rate={rate:.1f}/s, ETA={eta:.0f}s"
            )

        config = BacktestConfig(
            lookback_candles=lookback,
            pivot_bars=pivot_bars,
            cooldown_candles=cooldown,
            pivot_min_separation=pivot_sep,
        )

        try:
            metrics = run_backtest(candles, config)
        except ValueError:
            # Skip invalid combinations (e.g., insufficient data)
            continue

        results.append({
            "lookback": lookback,
            "pivot_bars": pivot_bars,
            "cooldown": cooldown,
            "pivot_min_separation": pivot_sep,
            "trend_filter": False,
            "volume_filter": False,
            "total_trades": metrics.total_trades,
            "win_rate": metrics.win_rate,
            "total_return_pct": metrics.total_return_pct,
            "max_drawdown_pct": metrics.max_drawdown_pct,
            "profit_factor": metrics.profit_factor,
            "sharpe_ratio": metrics.sharpe_ratio,
        })

    elapsed = time.time() - start_time
    print(f"\nCompleted {len(results)} runs in {elapsed:.1f}s")

    # Sort by total_return_pct descending
    results.sort(key=lambda r: r["total_return_pct"], reverse=True)

    # Print top 20
    print_table_header()
    for i, r in enumerate(results[:20], 1):
        m = BacktestMetrics(
            total_trades=r["total_trades"],
            win_rate=r["win_rate"],
            total_return_pct=r["total_return_pct"],
            max_drawdown_pct=r["max_drawdown_pct"],
            profit_factor=r["profit_factor"],
            sharpe_ratio=r["sharpe_ratio"],
        )
        print(format_table_row(
            i, r["lookback"], r["pivot_bars"], r["cooldown"],
            r["pivot_min_separation"], m,
        ))

    # ── Second Pass: Filter Comparison ────────────────────────────────
    print("\n\n" + "=" * 70)
    print("  FILTER COMPARISON — Top 5 parameter sets with filters")
    print("=" * 70)

    top5 = results[:5]
    filter_results: list[dict] = []

    filter_configs = [
        ("trend_only", True, False, 1.5),
        ("volume_only", False, True, 1.5),
        ("both", True, True, 1.5),
    ]

    for rank, base in enumerate(top5, 1):
        print(f"\n  Parameter set #{rank}: LB={base['lookback']}, "
              f"PB={base['pivot_bars']}, CD={base['cooldown']}, "
              f"Sep={base['pivot_min_separation']}")
        print(f"    {'Filter':<14} | {'Trades':>6} | {'WinRate':>7} | "
              f"{'Return':>9} | {'MaxDD':>7} | {'PF':>6} | {'Sharpe':>7}")
        print(f"    {'-'*70}")

        # Baseline (no filters)
        pf_str = ("∞" if base["profit_factor"] == float("inf")
                  else f"{base['profit_factor']:.2f}")
        print(f"    {'none':<14} | {base['total_trades']:>6} | "
              f"{base['win_rate']:>6.1f}% | "
              f"{base['total_return_pct']:>8.2f}% | "
              f"{base['max_drawdown_pct']:>6.2f}% | {pf_str:>6} | "
              f"{base['sharpe_ratio']:>7.3f}")

        for filter_name, trend_en, vol_en, vol_min in filter_configs:
            config = BacktestConfig(
                lookback_candles=base["lookback"],
                pivot_bars=base["pivot_bars"],
                cooldown_candles=base["cooldown"],
                pivot_min_separation=base["pivot_min_separation"],
                trend_filter_enabled=trend_en,
                trend_ema_fast=50,
                trend_ema_slow=200,
                volume_filter_enabled=vol_en,
                volume_spike_min=vol_min,
            )

            try:
                metrics = run_backtest(candles, config)
            except ValueError:
                continue

            pf_str = ("∞" if metrics.profit_factor == float("inf")
                      else f"{metrics.profit_factor:.2f}")
            print(f"    {filter_name:<14} | {metrics.total_trades:>6} | "
                  f"{metrics.win_rate:>6.1f}% | "
                  f"{metrics.total_return_pct:>8.2f}% | "
                  f"{metrics.max_drawdown_pct:>6.2f}% | {pf_str:>6} | "
                  f"{metrics.sharpe_ratio:>7.3f}")

            filter_results.append({
                "lookback": base["lookback"],
                "pivot_bars": base["pivot_bars"],
                "cooldown": base["cooldown"],
                "pivot_min_separation": base["pivot_min_separation"],
                "trend_filter": trend_en,
                "volume_filter": vol_en,
                "total_trades": metrics.total_trades,
                "win_rate": metrics.win_rate,
                "total_return_pct": metrics.total_return_pct,
                "max_drawdown_pct": metrics.max_drawdown_pct,
                "profit_factor": metrics.profit_factor,
                "sharpe_ratio": metrics.sharpe_ratio,
            })

    # ── Third Pass: AI Regime Filter ──────────────────────────────────
    print("\n\n" + "=" * 70)
    print("  AI REGIME FILTER — Top 5 parameter sets with AI regime filter")
    print("=" * 70)

    ai_filter_results: list[dict] = []

    for rank, base in enumerate(top5, 1):
        print(f"\n  Parameter set #{rank}: LB={base['lookback']}, "
              f"PB={base['pivot_bars']}, CD={base['cooldown']}, "
              f"Sep={base['pivot_min_separation']}")
        print(f"    {'Filter':<14} | {'Trades':>6} | {'WinRate':>7} | "
              f"{'Return':>9} | {'MaxDD':>7} | {'PF':>6} | {'Sharpe':>7}")
        print(f"    {'-'*70}")

        # Baseline (no filters)
        pf_str = ("∞" if base["profit_factor"] == float("inf")
                  else f"{base['profit_factor']:.2f}")
        print(f"    {'none':<14} | {base['total_trades']:>6} | "
              f"{base['win_rate']:>6.1f}% | "
              f"{base['total_return_pct']:>8.2f}% | "
              f"{base['max_drawdown_pct']:>6.2f}% | {pf_str:>6} | "
              f"{base['sharpe_ratio']:>7.3f}")

        # AI regime filter only
        config = BacktestConfig(
            lookback_candles=base["lookback"],
            pivot_bars=base["pivot_bars"],
            cooldown_candles=base["cooldown"],
            pivot_min_separation=base["pivot_min_separation"],
            ai_regime_filter_enabled=True,
            ai_min_confidence=0.5,
        )

        try:
            metrics = run_backtest(candles, config)
        except ValueError as e:
            print(f"    {'ai_regime':<14} | SKIPPED ({e})")
            continue

        pf_str = ("∞" if metrics.profit_factor == float("inf")
                  else f"{metrics.profit_factor:.2f}")
        print(f"    {'ai_regime':<14} | {metrics.total_trades:>6} | "
              f"{metrics.win_rate:>6.1f}% | "
              f"{metrics.total_return_pct:>8.2f}% | "
              f"{metrics.max_drawdown_pct:>6.2f}% | {pf_str:>6} | "
              f"{metrics.sharpe_ratio:>7.3f}")

        ai_filter_results.append({
            "lookback": base["lookback"],
            "pivot_bars": base["pivot_bars"],
            "cooldown": base["cooldown"],
            "pivot_min_separation": base["pivot_min_separation"],
            "trend_filter": False,
            "volume_filter": False,
            "ai_regime_filter": True,
            "total_trades": metrics.total_trades,
            "win_rate": metrics.win_rate,
            "total_return_pct": metrics.total_return_pct,
            "max_drawdown_pct": metrics.max_drawdown_pct,
            "profit_factor": metrics.profit_factor,
            "sharpe_ratio": metrics.sharpe_ratio,
        })

        # AI regime + trend filter
        config_combo = BacktestConfig(
            lookback_candles=base["lookback"],
            pivot_bars=base["pivot_bars"],
            cooldown_candles=base["cooldown"],
            pivot_min_separation=base["pivot_min_separation"],
            trend_filter_enabled=True,
            trend_ema_fast=50,
            trend_ema_slow=200,
            ai_regime_filter_enabled=True,
            ai_min_confidence=0.5,
        )

        try:
            metrics = run_backtest(candles, config_combo)
        except ValueError:
            continue

        pf_str = ("∞" if metrics.profit_factor == float("inf")
                  else f"{metrics.profit_factor:.2f}")
        print(f"    {'ai+trend':<14} | {metrics.total_trades:>6} | "
              f"{metrics.win_rate:>6.1f}% | "
              f"{metrics.total_return_pct:>8.2f}% | "
              f"{metrics.max_drawdown_pct:>6.2f}% | {pf_str:>6} | "
              f"{metrics.sharpe_ratio:>7.3f}")

        ai_filter_results.append({
            "lookback": base["lookback"],
            "pivot_bars": base["pivot_bars"],
            "cooldown": base["cooldown"],
            "pivot_min_separation": base["pivot_min_separation"],
            "trend_filter": True,
            "volume_filter": False,
            "ai_regime_filter": True,
            "total_trades": metrics.total_trades,
            "win_rate": metrics.win_rate,
            "total_return_pct": metrics.total_return_pct,
            "max_drawdown_pct": metrics.max_drawdown_pct,
            "profit_factor": metrics.profit_factor,
            "sharpe_ratio": metrics.sharpe_ratio,
        })

    # ── Save full results to CSV ──────────────────────────────────────
    all_results = results + filter_results + ai_filter_results
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)

    fieldnames = [
        "lookback", "pivot_bars", "cooldown", "pivot_min_separation",
        "trend_filter", "volume_filter", "ai_regime_filter",
        "total_trades", "win_rate",
        "total_return_pct", "max_drawdown_pct", "profit_factor", "sharpe_ratio",
    ]

    # Ensure all rows have the ai_regime_filter field
    for r in all_results:
        if "ai_regime_filter" not in r:
            r["ai_regime_filter"] = False

    with open(OUTPUT_PATH, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(all_results)

    print(f"\n\nFull results saved to: {OUTPUT_PATH}")
    print(f"Total rows: {len(all_results)} "
          f"({len(results)} base + {len(filter_results)} with filters "
          f"+ {len(ai_filter_results)} with AI regime filter)")


if __name__ == "__main__":
    main()
