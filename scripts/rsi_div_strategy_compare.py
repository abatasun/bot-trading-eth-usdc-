"""RSI Divergence Strategy Comparison — 90-day backtest.

Runs 6 strategy variants on the full 90-day dataset and prints a
comparative performance table. Identifies the best strategy by
risk-adjusted return (Sharpe ratio).

Strategies:
1. Baseline: Current best params (PB=5, Sep=30, CD=6, volume_filter=True)
2. MTF: Baseline + multi-timeframe RSI confirmation
3. Partial: Baseline + 33% position sizing per trade
4. Extreme: Baseline + RSI extreme zones filter (<=30 buy, >=70 sell)
5. Hybrid: Baseline + TP/SL/trailing stop exits
6. Combined: MTF + Extreme + Partial (all improvements together)
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Tuple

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

DATA_PATH = "logs/data/ethusdc_5m_90d.csv"
OUTPUT_PATH = "logs/strategy_compare_results.txt"


@dataclass
class StrategyVariant:
    """A named strategy configuration for comparison."""
    name: str
    config: BacktestConfig
    description: str


def build_strategies() -> List[StrategyVariant]:
    """Build all strategy variants for comparison."""

    # Baseline: current best params
    baseline = BacktestConfig(
        pivot_bars=5,
        pivot_min_separation=30,
        cooldown_candles=6,
        volume_filter_enabled=True,
    )

    # MTF: Baseline + multi-timeframe confirmation
    mtf = BacktestConfig(
        pivot_bars=5,
        pivot_min_separation=30,
        cooldown_candles=6,
        volume_filter_enabled=True,
        mtf_confirmation_enabled=True,
    )

    # Partial: Baseline + 33% position sizing
    partial = BacktestConfig(
        pivot_bars=5,
        pivot_min_separation=30,
        cooldown_candles=6,
        volume_filter_enabled=True,
        position_size_pct=0.33,
    )

    # Extreme: Baseline + RSI extreme zones
    extreme = BacktestConfig(
        pivot_bars=5,
        pivot_min_separation=30,
        cooldown_candles=6,
        volume_filter_enabled=True,
        rsi_extreme_filter_enabled=True,
        rsi_extreme_bullish_max=30.0,
        rsi_extreme_bearish_min=70.0,
    )

    # Hybrid: Baseline + TP/SL/trailing exits
    hybrid = BacktestConfig(
        pivot_bars=5,
        pivot_min_separation=30,
        cooldown_candles=6,
        volume_filter_enabled=True,
        hybrid_mode_enabled=True,
    )

    # Combined: MTF + Extreme + Partial
    combined = BacktestConfig(
        pivot_bars=5,
        pivot_min_separation=30,
        cooldown_candles=6,
        volume_filter_enabled=True,
        mtf_confirmation_enabled=True,
        rsi_extreme_filter_enabled=True,
        rsi_extreme_bullish_max=30.0,
        rsi_extreme_bearish_min=70.0,
        position_size_pct=0.33,
    )

    return [
        StrategyVariant("Baseline", baseline, "PB=5, Sep=30, CD=6, vol_filter"),
        StrategyVariant("MTF", mtf, "Baseline + 1H RSI confirmation"),
        StrategyVariant("Partial", partial, "Baseline + 33% position sizing"),
        StrategyVariant("Extreme", extreme, "Baseline + RSI extreme zones (30/70)"),
        StrategyVariant("Hybrid", hybrid, "Baseline + TP/SL/trailing exits"),
        StrategyVariant("Combined", combined, "MTF + Extreme + Partial"),
    ]


def format_table(results: List[Tuple[str, BacktestMetrics]]) -> str:
    """Format results as a comparison table."""
    header = (
        f"{'Strategy':<14} | {'Trades':>6} | {'WinRate':>7} | "
        f"{'Return':>8} | {'MaxDD':>7} | {'PF':>6} | {'Sharpe':>7}"
    )
    separator = "-" * len(header)

    lines = [header, separator]

    for name, m in results:
        pf_str = "∞" if m.profit_factor == float("inf") else f"{m.profit_factor:.2f}"
        ret_str = f"{m.total_return_pct:+.2f}%"
        lines.append(
            f"{name:<14} | {m.total_trades:>6} | {m.win_rate:>6.1f}% | "
            f"{ret_str:>8} | {m.max_drawdown_pct:>6.2f}% | {pf_str:>6} | "
            f"{m.sharpe_ratio:>7.3f}"
        )

    return "\n".join(lines)


def find_best_strategy(results: List[Tuple[str, BacktestMetrics]]) -> str:
    """Identify best strategy by composite score.

    Score = Sharpe * 0.4 + Return * 0.3 + (100 - MaxDD) * 0.2 + WinRate * 0.1
    Normalized to comparable scales.
    """
    if not results:
        return "No results"

    scores: List[Tuple[str, float, str]] = []
    for name, m in results:
        # Normalize components
        sharpe_score = m.sharpe_ratio  # already scaled
        return_score = m.total_return_pct / 10.0  # scale down
        dd_score = (100 - m.max_drawdown_pct) / 100.0  # 0-1 range
        wr_score = m.win_rate / 100.0  # 0-1 range
        pf_score = min(m.profit_factor, 5.0) / 5.0  # cap at 5, normalize

        composite = (
            sharpe_score * 0.30 +
            return_score * 0.25 +
            dd_score * 0.15 +
            wr_score * 0.15 +
            pf_score * 0.15
        )
        scores.append((name, composite, ""))

    scores.sort(key=lambda x: x[1], reverse=True)
    best_name = scores[0][0]
    best_score = scores[0][1]

    ranking = "\n".join(
        f"  {i+1}. {name} (score: {score:.4f})"
        for i, (name, score, _) in enumerate(scores)
    )

    return f"Best Strategy: {best_name} (composite score: {best_score:.4f})\n\nRanking:\n{ranking}"


def main() -> None:
    """Run strategy comparison."""
    print("=" * 70)
    print("  RSI DIVERGENCE STRATEGY COMPARISON — 90-Day Backtest")
    print("=" * 70)
    print()

    # Load data
    print(f"Loading data from {DATA_PATH}...")
    t0 = time.time()
    candles = load_candles_from_csv(DATA_PATH)
    load_time = time.time() - t0
    print(f"  Loaded {len(candles)} candles in {load_time:.2f}s")
    print(f"  Date range: {candles[0].ts} → {candles[-1].ts}")
    days = (candles[-1].ts - candles[0].ts) / 86400
    print(f"  Duration: {days:.1f} days")
    print()

    # Build strategies
    strategies = build_strategies()
    results: List[Tuple[str, BacktestMetrics]] = []

    # Run each strategy
    for variant in strategies:
        print(f"Running {variant.name}... ", end="", flush=True)
        t0 = time.time()
        try:
            metrics = run_backtest(candles, variant.config)
            elapsed = time.time() - t0
            results.append((variant.name, metrics))
            print(f"done ({elapsed:.2f}s) — {metrics.total_trades} trades, "
                  f"{metrics.total_return_pct:+.2f}% return")
        except Exception as e:
            elapsed = time.time() - t0
            print(f"FAILED ({elapsed:.2f}s): {e}")
            # Add zero metrics for failed strategies
            results.append((variant.name, BacktestMetrics(
                total_trades=0, win_rate=0.0, total_return_pct=0.0,
                max_drawdown_pct=0.0, profit_factor=0.0, sharpe_ratio=0.0,
            )))

    # Print comparison table
    print()
    print("=" * 70)
    print("  COMPARISON RESULTS")
    print("=" * 70)
    print()
    table = format_table(results)
    print(table)
    print()

    # Find best strategy
    print("-" * 70)
    recommendation = find_best_strategy(results)
    print()
    print(recommendation)
    print()

    # Strategy descriptions
    print("-" * 70)
    print("Strategy Descriptions:")
    for variant in strategies:
        print(f"  {variant.name:<14}: {variant.description}")
    print()

    # Save results to file
    output_path = Path(OUTPUT_PATH)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write("RSI DIVERGENCE STRATEGY COMPARISON — 90-Day Backtest\n")
        f.write("=" * 70 + "\n\n")
        f.write(f"Data: {DATA_PATH}\n")
        f.write(f"Candles: {len(candles)}\n")
        f.write(f"Duration: {days:.1f} days\n\n")
        f.write(table + "\n\n")
        f.write("-" * 70 + "\n")
        f.write(recommendation + "\n\n")
        f.write("-" * 70 + "\n")
        f.write("Strategy Descriptions:\n")
        for variant in strategies:
            f.write(f"  {variant.name:<14}: {variant.description}\n")
        f.write("\n")

    print(f"Results saved to: {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
