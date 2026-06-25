"""RSI Divergence Walk-Forward Validation.

Splits 90-day 5-minute data into 6 folds of 15 days each (4320 candles).
Uses expanding-window walk-forward optimization:
  - Run 1: Train on folds 0-1 (30d), Test on fold 2 (15d)
  - Run 2: Train on folds 0-2 (45d), Test on fold 3 (15d)
  - Run 3: Train on folds 0-3 (60d), Test on fold 4 (15d)
  - Run 4: Train on folds 0-4 (75d), Test on fold 5 (15d)

For each run, optimizes parameters on training data (in-sample) and validates
on the next fold (out-of-sample). Reports per-fold and aggregate OOS metrics.
"""

from __future__ import annotations

import itertools
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List

# Add project root to path
project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

from src.rsi_divergence.backtest import (
    BacktestConfig,
    BacktestMetrics,
    load_candles_from_csv,
    run_backtest,
)
from src.models import Candle


# ── Configuration ─────────────────────────────────────────────────────────

DATA_PATH = "logs/data/ethusdc_5m_90d.csv"
CANDLES_PER_FOLD = 4320  # 15 days × 288 candles/day
N_FOLDS = 6

# Parameter grid (72 combinations)
PARAM_GRID = {
    "pivot_bars": [3, 5, 7],
    "cooldown_candles": [6, 12, 18],
    "pivot_min_separation": [20, 30],
    "trend_filter_enabled": [True, False],
    "volume_filter_enabled": [True, False],
}


# ── Data Structures ───────────────────────────────────────────────────────


@dataclass
class WalkForwardResult:
    fold: int
    train_days: int
    test_days: int
    best_params: dict
    train_metrics: BacktestMetrics
    test_metrics: BacktestMetrics


# ── Core Functions ────────────────────────────────────────────────────────


def optimize_on_train(candles: List[Candle]) -> tuple:
    """Find best params on training data by total_return_pct."""
    best_return = -999.0
    best_params = {}
    best_metrics = None

    keys = list(PARAM_GRID.keys())
    values = list(PARAM_GRID.values())

    for combo in itertools.product(*values):
        params = dict(zip(keys, combo))
        config = BacktestConfig(
            lookback_candles=500,
            rsi_period=14,
            **params,
        )
        try:
            metrics = run_backtest(candles, config)
            if metrics.total_return_pct > best_return:
                best_return = metrics.total_return_pct
                best_params = params
                best_metrics = metrics
        except (ValueError, Exception):
            continue

    return best_params, best_metrics


def validate_on_test(candles: List[Candle], params: dict) -> BacktestMetrics:
    """Run backtest with given params on test data."""
    config = BacktestConfig(
        lookback_candles=500,
        rsi_period=14,
        **params,
    )
    return run_backtest(candles, config)


# ── Main ──────────────────────────────────────────────────────────────────


def main():
    start_time = time.time()

    print("=" * 60)
    print("  RSI DIVERGENCE -- WALK-FORWARD VALIDATION")
    print("=" * 60)

    candles = load_candles_from_csv(str(project_root / DATA_PATH))
    print(f"\n  Loaded {len(candles)} candles ({len(candles)/288:.0f} days)")
    print(f"  Folds: {N_FOLDS} x {CANDLES_PER_FOLD} candles ({CANDLES_PER_FOLD/288:.0f} days each)")

    n_combos = 1
    for v in PARAM_GRID.values():
        n_combos *= len(v)
    print(f"  Parameter grid: {n_combos} combinations per fold")

    # Split into folds
    folds = []
    for i in range(N_FOLDS):
        start = i * CANDLES_PER_FOLD
        end = start + CANDLES_PER_FOLD
        folds.append(candles[start:end])

    results: List[WalkForwardResult] = []

    # Walk-forward: train on growing window, test on next fold
    for test_fold_idx in range(2, N_FOLDS):
        train_candles = []
        for j in range(test_fold_idx):
            train_candles.extend(folds[j])
        test_candles = folds[test_fold_idx]

        train_days = len(train_candles) / 288
        test_days = len(test_candles) / 288

        print(f"\n{'='*60}")
        print(f"  FOLD {test_fold_idx}: Train {train_days:.0f}d -> Test {test_days:.0f}d")
        print(f"{'='*60}")

        # Optimize on training data
        fold_start = time.time()
        print(f"  Optimizing on training data ({n_combos} combos)...")
        best_params, train_metrics = optimize_on_train(train_candles)

        if train_metrics is None:
            print("  WARNING: No valid results on training data, skipping fold")
            continue

        elapsed = time.time() - fold_start
        print(f"  Optimization done in {elapsed:.1f}s")
        print(f"  Best params: {best_params}")
        print(f"  Train: return={train_metrics.total_return_pct:+.2f}%, "
              f"trades={train_metrics.total_trades}, "
              f"win={train_metrics.win_rate:.1f}%, "
              f"PF={train_metrics.profit_factor:.2f}")

        # Validate on test data
        print("  Validating on test data...")
        try:
            test_metrics = validate_on_test(test_candles, best_params)
        except (ValueError, Exception) as e:
            print(f"  Test SKIPPED: {e}")
            continue

        print(f"  Test:  return={test_metrics.total_return_pct:+.2f}%, "
              f"trades={test_metrics.total_trades}, "
              f"win={test_metrics.win_rate:.1f}%, "
              f"DD={test_metrics.max_drawdown_pct:.2f}%, "
              f"PF={test_metrics.profit_factor:.2f}")

        results.append(WalkForwardResult(
            fold=test_fold_idx,
            train_days=int(train_days),
            test_days=int(test_days),
            best_params=best_params,
            train_metrics=train_metrics,
            test_metrics=test_metrics,
        ))

    # ── Final Summary ─────────────────────────────────────────────────────

    total_time = time.time() - start_time

    print(f"\n\n{'='*60}")
    print("  WALK-FORWARD VALIDATION SUMMARY")
    print(f"{'='*60}")

    if not results:
        print("  No valid results!")
        return

    oos_returns = [r.test_metrics.total_return_pct for r in results]
    oos_wins = [r.test_metrics.win_rate for r in results]
    oos_dds = [r.test_metrics.max_drawdown_pct for r in results]
    oos_trades = [r.test_metrics.total_trades for r in results]
    profitable_folds = sum(1 for r in oos_returns if r > 0)

    print(f"\n  Folds tested:           {len(results)}")
    print(f"  Profitable folds:       {profitable_folds}/{len(results)}")
    print(f"  Avg OOS return:         {sum(oos_returns)/len(oos_returns):+.2f}%")
    print(f"  Avg OOS win rate:       {sum(oos_wins)/len(oos_wins):.1f}%")
    print(f"  Avg OOS max drawdown:   {sum(oos_dds)/len(oos_dds):.2f}%")
    print(f"  Avg OOS trades/fold:    {sum(oos_trades)/len(oos_trades):.1f}")
    print(f"  Total OOS trades:       {sum(oos_trades)}")

    # Per-fold detail table
    print(f"\n  {'Fold':<6} {'Train':>6} {'Test':>6} {'IS Ret':>8} {'OOS Ret':>8} {'OOS Win':>8} {'OOS DD':>7} {'Trades':>7}")
    print(f"  {'-'*58}")
    for r in results:
        print(f"  {r.fold:<6} {r.train_days:>5}d {r.test_days:>5}d "
              f"{r.train_metrics.total_return_pct:>+7.2f}% "
              f"{r.test_metrics.total_return_pct:>+7.2f}% "
              f"{r.test_metrics.win_rate:>7.1f}% "
              f"{r.test_metrics.max_drawdown_pct:>6.2f}% "
              f"{r.test_metrics.total_trades:>6}")

    # Verdict
    avg_oos = sum(oos_returns) / len(oos_returns)
    majority_profitable = profitable_folds > len(results) / 2

    print(f"\n  {'='*58}")
    if avg_oos > 0 and majority_profitable:
        print("  VERDICT: PASS -- Strategy shows out-of-sample edge")
        print(f"  (avg OOS return {avg_oos:+.2f}%, {profitable_folds}/{len(results)} folds profitable)")
    else:
        print("  VERDICT: FAIL -- Strategy does NOT show reliable out-of-sample edge")
        print(f"  (avg OOS return {avg_oos:+.2f}%, {profitable_folds}/{len(results)} folds profitable)")
        print("  Recommendation: Do NOT deploy to live trading with current parameters.")
    print(f"  {'='*58}")

    print(f"\n  Total runtime: {total_time:.1f}s")


if __name__ == "__main__":
    main()
