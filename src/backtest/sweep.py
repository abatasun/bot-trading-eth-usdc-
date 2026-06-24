"""Parameter Sweep module for detector backtesting.

Runs backtest iterations across all valid parameter combinations in parallel
using multiprocessing. Ranks results by configurable optimization target and
returns top-N results.

Requirements: 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8, 5.9, 5.10, 5.11
"""

from __future__ import annotations

import itertools
import logging
import multiprocessing
import os
import time
from typing import Any

from src.backtest.data_models import (
    CandleData,
    FundingData,
    PerformanceMetrics,
    SweepConfig,
    SweepResult,
)
from src.backtest.detector_metrics import compute_performance_metrics
from src.backtest.detector_runner import (
    BOTTOM_SIGNAL_TYPES,
    TOP_SIGNAL_TYPES,
    run_sliding_window,
)

logger = logging.getLogger(__name__)

# Default warmup bars per detector type
_DEFAULT_WARMUP = {"top": 60, "bottom": 100}

# Optimization targets where higher is better (descending sort)
_DESCENDING_TARGETS = {"accuracy_rate", "average_return", "median_return"}

# Optimization targets where lower is better (ascending sort)
_ASCENDING_TARGETS = {"false_positive_rate"}

# Maximum allowed combinations
_MAX_COMBINATIONS = 50_000


def run_parameter_sweep(
    candles: list[CandleData],
    funding_rates: list[FundingData] | None,
    detector_type: str,
    sweep_config: SweepConfig,
    lookforward_candles: int,
    accuracy_threshold_pct: float,
) -> list[SweepResult]:
    """Run backtest for all valid parameter combinations.

    Uses multiprocessing for parallelism.
    Returns top-N results ranked by optimization target.

    Parameters
    ----------
    candles : list[CandleData]
        Historical 4H candle data.
    funding_rates : list[FundingData] | None
        Historical funding rate data, or None if unavailable.
    detector_type : str
        "top" or "bottom" — which detector to sweep.
    sweep_config : SweepConfig
        Configuration defining parameter ranges and sweep settings.
    lookforward_candles : int
        Number of candles to look forward for metric calculation.
    accuracy_threshold_pct : float
        Minimum percentage move to count as accurate.

    Returns
    -------
    list[SweepResult]
        Top-N results ranked by optimization target.

    Raises
    ------
    ValueError
        If total combinations exceed max_combinations limit or all combinations
        are invalid.
    """
    # Determine signal types for this detector
    signal_types = (
        TOP_SIGNAL_TYPES if detector_type == "top" else BOTTOM_SIGNAL_TYPES
    )

    # Calculate total combination count BEFORE generating them (avoid OOM)
    total_count = _count_combinations(sweep_config, signal_types)
    max_combos = sweep_config.max_combinations
    if total_count > max_combos:
        raise ValueError(
            f"Total combinations ({total_count}) exceeds maximum "
            f"allowed limit ({max_combos}). Reduce parameter ranges."
        )

    # Generate all parameter combinations
    all_combinations = _generate_combinations(sweep_config, signal_types)

    # Validate combinations and filter invalid ones
    valid_combinations, skip_count = _filter_valid_combinations(all_combinations)

    if skip_count > 0:
        logger.info("Skipped %d invalid parameter combinations.", skip_count)

    if not valid_combinations:
        raise ValueError(
            f"Zero valid combinations found. All {skip_count} combinations "
            f"were invalid (exit_threshold >= confluence_threshold, "
            f"negative weights, or all weights zero)."
        )

    # Determine worker count
    workers = _resolve_workers(sweep_config.workers)

    logger.info(
        "Starting parameter sweep: %d valid combinations, %d workers.",
        len(valid_combinations),
        workers,
    )

    # Prepare arguments for parallel execution
    warmup_bars = _DEFAULT_WARMUP.get(detector_type, 60)

    # Run sweep iterations
    results = _execute_sweep(
        valid_combinations=valid_combinations,
        candles=candles,
        funding_rates=funding_rates,
        detector_type=detector_type,
        lookforward_candles=lookforward_candles,
        accuracy_threshold_pct=accuracy_threshold_pct,
        warmup_bars=warmup_bars,
        workers=workers,
    )

    # Rank results by optimization target
    ranked = _rank_results(
        results=results,
        optimization_target=sweep_config.optimization_target,
        top_n=sweep_config.top_n,
    )

    return ranked


def _count_combinations(
    sweep_config: SweepConfig,
    signal_types: list[str],
) -> int:
    """Calculate total number of combinations WITHOUT generating them.

    This avoids memory issues when the grid is too large.
    """
    threshold_count = len(_frange(*sweep_config.threshold_range))

    if sweep_config.exit_threshold_range is not None:
        exit_count = len(_frange(*sweep_config.exit_threshold_range))
    else:
        exit_count = threshold_count

    weight_count = len(_frange(*sweep_config.weight_range))
    weight_combos = weight_count ** len(signal_types)

    return threshold_count * exit_count * weight_combos


def _generate_combinations(
    sweep_config: SweepConfig,
    signal_types: list[str],
) -> list[dict[str, float]]:
    """Generate all parameter combinations from SweepConfig ranges.

    Each combination is a dict with keys:
    - 'confluence_threshold': float
    - 'exit_threshold': float
    - signal weight keys (e.g., 'rsi_overbought', 'volume', etc.)
    """
    # Generate threshold values
    threshold_values = _frange(*sweep_config.threshold_range)

    # Generate exit threshold values
    if sweep_config.exit_threshold_range is not None:
        exit_threshold_values = _frange(*sweep_config.exit_threshold_range)
    else:
        # Default: use same range as threshold but shifted down
        exit_threshold_values = _frange(*sweep_config.threshold_range)

    # Generate weight values for each signal type
    weight_values = _frange(*sweep_config.weight_range)

    # Build all combinations
    # Each combination = (confluence_threshold, exit_threshold, weight_1, weight_2, ...)
    weight_combos = list(itertools.product(weight_values, repeat=len(signal_types)))

    combinations: list[dict[str, float]] = []
    for ct in threshold_values:
        for et in exit_threshold_values:
            for wc in weight_combos:
                combo: dict[str, float] = {
                    "confluence_threshold": ct,
                    "exit_threshold": et,
                }
                for i, signal_type in enumerate(signal_types):
                    combo[signal_type] = wc[i]
                combinations.append(combo)

    return combinations


def _filter_valid_combinations(
    combinations: list[dict[str, float]],
) -> tuple[list[dict[str, float]], int]:
    """Filter out invalid parameter combinations.

    Valid combination requires:
    - exit_threshold < confluence_threshold
    - All weights >= 0
    - At least one weight > 0

    Returns
    -------
    tuple[list[dict[str, float]], int]
        (valid_combinations, skip_count)
    """
    valid: list[dict[str, float]] = []
    skip_count = 0

    for combo in combinations:
        if _is_valid_combination(combo):
            valid.append(combo)
        else:
            skip_count += 1

    return valid, skip_count


def _is_valid_combination(combo: dict[str, float]) -> bool:
    """Check if a parameter combination is valid.

    Rules:
    - exit_threshold < confluence_threshold
    - All weights >= 0
    - At least one weight > 0
    """
    ct = combo["confluence_threshold"]
    et = combo["exit_threshold"]

    # exit_threshold must be strictly less than confluence_threshold
    if et >= ct:
        return False

    # Extract weight values (all keys except thresholds)
    weight_keys = [k for k in combo if k not in ("confluence_threshold", "exit_threshold")]
    weights = [combo[k] for k in weight_keys]

    # All weights must be >= 0
    if any(w < 0 for w in weights):
        return False

    # At least one weight must be > 0
    if not any(w > 0 for w in weights):
        return False

    return True


def _resolve_workers(workers: int) -> int:
    """Resolve worker count from config value.

    -1 means CPU count - 1 (minimum 1).
    """
    if workers == -1:
        cpu_count = os.cpu_count() or 2
        return max(1, cpu_count - 1)
    return max(1, min(workers, 32))


def _execute_sweep(
    valid_combinations: list[dict[str, float]],
    candles: list[CandleData],
    funding_rates: list[FundingData] | None,
    detector_type: str,
    lookforward_candles: int,
    accuracy_threshold_pct: float,
    warmup_bars: int,
    workers: int,
) -> list[tuple[dict[str, float], PerformanceMetrics]]:
    """Execute sweep iterations in parallel using multiprocessing.

    Displays progress indicator with current/total and ETA.
    """
    total = len(valid_combinations)
    results: list[tuple[dict[str, float], PerformanceMetrics]] = []

    # Prepare worker arguments
    # We pass candles/funding_rates as shared data via initializer to avoid
    # pickling large data for each task
    worker_args = [
        (
            combo,
            candles,
            funding_rates,
            detector_type,
            lookforward_candles,
            accuracy_threshold_pct,
            warmup_bars,
        )
        for combo in valid_combinations
    ]

    start_time = time.time()
    completed = 0
    last_progress_time = start_time

    if workers == 1 or total <= 5:
        # Sequential execution for small sweeps or single worker
        for args in worker_args:
            result = _run_single_iteration(args)
            results.append(result)
            completed += 1
            _maybe_print_progress(completed, total, start_time, last_progress_time)
    else:
        # Parallel execution
        with multiprocessing.Pool(processes=workers) as pool:
            for result in pool.imap_unordered(_run_single_iteration, worker_args):
                results.append(result)
                completed += 1
                now = time.time()
                if now - last_progress_time >= 5.0 or completed == total:
                    _print_progress(completed, total, start_time)
                    last_progress_time = now

    elapsed = time.time() - start_time
    logger.info(
        "Sweep completed: %d iterations in %.1f seconds.", total, elapsed
    )

    return results


def _run_single_iteration(
    args: tuple[
        dict[str, float],
        list[CandleData],
        list[FundingData] | None,
        str,
        int,
        float,
        int,
    ],
) -> tuple[dict[str, float], PerformanceMetrics]:
    """Run a single backtest iteration for one parameter combination.

    This function is designed to be called by multiprocessing.Pool.
    """
    (
        combo,
        candles,
        funding_rates,
        detector_type,
        lookforward_candles,
        accuracy_threshold_pct,
        warmup_bars,
    ) = args

    confluence_threshold = combo["confluence_threshold"]
    exit_threshold = combo["exit_threshold"]

    # Extract weights (all keys except thresholds)
    weights = {
        k: v for k, v in combo.items()
        if k not in ("confluence_threshold", "exit_threshold")
    }

    # Run sliding window detector
    alerts = run_sliding_window(
        candles=candles,
        funding_rates=funding_rates,
        detector_type=detector_type,
        confluence_threshold=confluence_threshold,
        exit_threshold=exit_threshold,
        weights=weights,
        warmup_bars=warmup_bars,
    )

    # Compute performance metrics
    metrics = compute_performance_metrics(
        alerts=alerts,
        candles=candles,
        detector_type=detector_type,
        lookforward_candles=lookforward_candles,
        accuracy_threshold_pct=accuracy_threshold_pct,
    )

    return combo, metrics


def _rank_results(
    results: list[tuple[dict[str, float], PerformanceMetrics]],
    optimization_target: str,
    top_n: int,
) -> list[SweepResult]:
    """Rank results by optimization target and return top-N.

    Ranking rules:
    - Descending for accuracy_rate, average_return, median_return
    - Ascending for false_positive_rate
    - Ties broken by lowest max_drawdown, then alphabetical asset

    Results with None metric values are ranked last.
    """
    reverse = optimization_target in _DESCENDING_TARGETS

    def sort_key(item: tuple[dict[str, float], PerformanceMetrics]) -> tuple:
        _, metrics = item
        target_value = getattr(metrics, optimization_target, None)

        # None values go to the end (use inf so they sort last in ascending order)
        if target_value is None:
            primary = float("inf")
        else:
            # For descending sort, negate so that higher values come first
            primary = -target_value if reverse else target_value

        # Tie-breaker 1: lowest max_drawdown (ascending)
        drawdown = metrics.max_drawdown if metrics.max_drawdown is not None else float("inf")

        # Tie-breaker 2: alphabetical asset (from params, default empty)
        # Since sweep runs on a single asset context, we use params as proxy
        # For determinism, use a stable representation of the params
        param_key = _params_sort_key(item[0])

        return (primary, drawdown, param_key)

    sorted_results = sorted(results, key=sort_key)

    # Take top-N and assign ranks
    top_results: list[SweepResult] = []
    for rank_idx, (combo, metrics) in enumerate(sorted_results[:top_n], start=1):
        top_results.append(
            SweepResult(
                params=combo,
                metrics=metrics,
                asset="",  # Asset is set by the caller
                rank=rank_idx,
            )
        )

    return top_results


def _params_sort_key(params: dict[str, float]) -> str:
    """Create a deterministic string key from params for tie-breaking."""
    # Sort by key name for determinism, then format values
    sorted_items = sorted(params.items())
    return "|".join(f"{k}={v:.6f}" for k, v in sorted_items)


def _frange(start: float, end: float, step: float) -> list[float]:
    """Generate a list of float values from start to end (inclusive) with given step.

    Uses integer arithmetic internally to avoid floating point accumulation errors.
    """
    if step <= 0:
        raise ValueError(f"Step must be positive, got {step}")

    # Use integer arithmetic to avoid float precision issues
    # Multiply by a precision factor, do integer range, then divide back
    precision = 10
    # Determine the number of decimal places in step
    step_str = f"{step:.10f}".rstrip("0")
    if "." in step_str:
        decimals = len(step_str.split(".")[1])
        precision = 10 ** decimals
    else:
        precision = 1

    start_int = round(start * precision)
    end_int = round(end * precision)
    step_int = round(step * precision)

    if step_int <= 0:
        raise ValueError(f"Step too small after precision conversion: {step}")

    values: list[float] = []
    current = start_int
    while current <= end_int:
        values.append(current / precision)
        current += step_int

    return values


def _maybe_print_progress(
    completed: int, total: int, start_time: float, last_progress_time: float
) -> None:
    """Print progress if enough time has elapsed (>= 5 seconds)."""
    now = time.time()
    if now - last_progress_time >= 5.0 or completed == total:
        _print_progress(completed, total, start_time)


def _print_progress(completed: int, total: int, start_time: float) -> None:
    """Print progress indicator with current/total and ETA."""
    elapsed = time.time() - start_time
    if completed > 0 and elapsed > 0:
        rate = completed / elapsed
        remaining = total - completed
        eta_seconds = remaining / rate if rate > 0 else 0
        eta_str = _format_eta(eta_seconds)
    else:
        eta_str = "calculating..."

    logger.info(
        "Progress: %d/%d iterations (ETA: %s)", completed, total, eta_str
    )


def _format_eta(seconds: float) -> str:
    """Format ETA seconds into human-readable string."""
    if seconds < 60:
        return f"{seconds:.0f}s"
    elif seconds < 3600:
        minutes = seconds / 60
        return f"{minutes:.1f}m"
    else:
        hours = seconds / 3600
        return f"{hours:.1f}h"
