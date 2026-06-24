"""Reporter module for backtesting engine output formatting and CSV export.

Provides ASCII-formatted summary tables for terminal display, CSV export
for results and alert events, report generation with per-asset metrics,
overall weighted averages, best/worst asset identification, and sweep
comparison tables.

Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7, 6.8
"""

from __future__ import annotations

import csv
import os
from pathlib import Path

from src.backtest.data_models import AlertEvent, PerformanceMetrics, SweepResult


# --- Number Formatting Helpers ---


def _fmt_pct(value: float | None) -> str:
    """Format percentage with 2 decimal places, or 'N/A' if None."""
    if value is None:
        return "N/A"
    return f"{value:.2f}"


def _fmt_confluence(value: float | None) -> str:
    """Format confluence score with 3 decimal places, or 'N/A' if None."""
    if value is None:
        return "N/A"
    return f"{value:.3f}"


def _fmt_price(value: float | None) -> str:
    """Format price with 2 decimal places, or 'N/A' if None."""
    if value is None:
        return "N/A"
    return f"{value:.2f}"


def _fmt_duration(value: float | None) -> str:
    """Format duration with 1 decimal place, or 'N/A' if None."""
    if value is None:
        return "N/A"
    return f"{value:.1f}"


# --- ASCII Table Formatting ---


def format_summary_table(
    results: list[tuple[str, PerformanceMetrics]],
) -> str:
    """Format results as ASCII table for terminal display.

    Columns: Asset, Total Alerts, Accuracy Rate (%), Average Return (%),
    Max Drawdown (%), Avg Duration (candles).

    Parameters
    ----------
    results : list[tuple[str, PerformanceMetrics]]
        List of (asset_symbol, metrics) tuples.

    Returns
    -------
    str
        ASCII-formatted table string.

    Requirements: 6.1, 6.4, 6.7
    """
    if not results:
        return "No results to display."

    # Check if all results have zero alerts
    total_alerts_all = sum(m.total_alerts for _, m in results)
    if total_alerts_all == 0:
        return "No alerts were triggered for the given configuration and date range."

    # Column headers
    headers = [
        "Asset",
        "Total Alerts",
        "Accuracy (%)",
        "Avg Return (%)",
        "Max Drawdown (%)",
        "Avg Duration",
    ]

    # Build rows
    rows: list[list[str]] = []
    for asset, metrics in results:
        rows.append([
            asset,
            str(metrics.total_alerts),
            _fmt_pct(metrics.accuracy_rate),
            _fmt_pct(metrics.average_return),
            _fmt_pct(metrics.max_drawdown),
            _fmt_duration(metrics.average_duration_candles),
        ])

    # Calculate column widths
    col_widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            col_widths[i] = max(col_widths[i], len(cell))

    # Build table
    separator = "+" + "+".join("-" * (w + 2) for w in col_widths) + "+"
    header_line = "|" + "|".join(
        f" {h:<{col_widths[i]}} " for i, h in enumerate(headers)
    ) + "|"

    lines = [separator, header_line, separator]
    for row in rows:
        row_line = "|" + "|".join(
            f" {cell:<{col_widths[i]}} " for i, cell in enumerate(row)
        ) + "|"
        lines.append(row_line)
    lines.append(separator)

    return "\n".join(lines)


# --- CSV Export ---


def _ensure_output_dir(output_path: str) -> None:
    """Create output directory (including parents) if it doesn't exist.

    Requirements: 6.8
    """
    directory = os.path.dirname(output_path)
    if directory:
        Path(directory).mkdir(parents=True, exist_ok=True)


def export_results_csv(
    results: list[tuple[str, PerformanceMetrics]],
    output_path: str,
) -> None:
    """Write performance metrics results to CSV file.

    Creates output directory if it doesn't exist.
    Writes headers-only CSV if no results or all have zero alerts.

    Parameters
    ----------
    results : list[tuple[str, PerformanceMetrics]]
        List of (asset_symbol, metrics) tuples.
    output_path : str
        Path to the output CSV file.

    Requirements: 6.2, 6.7, 6.8
    """
    _ensure_output_dir(output_path)

    fieldnames = [
        "asset",
        "total_alerts",
        "accuracy_rate",
        "false_positive_rate",
        "average_return",
        "median_return",
        "max_drawdown",
        "avg_duration",
    ]

    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()

        if not results:
            return

        for asset, metrics in results:
            writer.writerow({
                "asset": asset,
                "total_alerts": metrics.total_alerts,
                "accuracy_rate": _fmt_pct(metrics.accuracy_rate),
                "false_positive_rate": _fmt_pct(metrics.false_positive_rate),
                "average_return": _fmt_pct(metrics.average_return),
                "median_return": _fmt_pct(metrics.median_return),
                "max_drawdown": _fmt_pct(metrics.max_drawdown),
                "avg_duration": _fmt_duration(metrics.average_duration_candles),
            })


def export_alerts_csv(
    alerts: list[AlertEvent],
    output_path: str,
) -> None:
    """Write alert event details to CSV file.

    Creates output directory if it doesn't exist.
    Writes headers-only CSV if no alerts.

    Parameters
    ----------
    alerts : list[AlertEvent]
        List of alert events to export.
    output_path : str
        Path to the output CSV file.

    Requirements: 6.6, 6.7, 6.8
    """
    _ensure_output_dir(output_path)

    fieldnames = [
        "timestamp",
        "asset",
        "direction",
        "confluence_score",
        "signal_strengths",
        "entry_price",
        "exit_timestamp",
        "exit_price",
    ]

    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()

        if not alerts:
            return

        for alert in alerts:
            writer.writerow({
                "timestamp": alert.timestamp,
                "asset": alert.asset,
                "direction": alert.direction,
                "confluence_score": _fmt_confluence(alert.confluence_score),
                "signal_strengths": str(alert.signal_strengths),
                "entry_price": _fmt_price(alert.entry_price),
                "exit_timestamp": alert.exit_timestamp if alert.exit_timestamp else "",
                "exit_price": _fmt_price(alert.exit_price) if alert.exit_price else "",
            })


# --- Report Generation ---


def generate_report(
    results: list[tuple[str, PerformanceMetrics]],
) -> str:
    """Generate a comprehensive summary report with per-asset metrics,
    overall weighted averages, and best/worst asset identification.

    Parameters
    ----------
    results : list[tuple[str, PerformanceMetrics]]
        List of (asset_symbol, metrics) tuples.

    Returns
    -------
    str
        Formatted report string.

    Requirements: 6.3
    """
    if not results:
        return "No results to display."

    total_alerts_all = sum(m.total_alerts for _, m in results)
    if total_alerts_all == 0:
        return "No alerts were triggered for the given configuration and date range."

    lines: list[str] = []

    # Per-asset metrics table
    lines.append("=" * 70)
    lines.append("BACKTEST PERFORMANCE REPORT")
    lines.append("=" * 70)
    lines.append("")
    lines.append(format_summary_table(results))
    lines.append("")

    # Overall weighted averages
    lines.append("-" * 70)
    lines.append("OVERALL METRICS (alert-count-weighted averages)")
    lines.append("-" * 70)

    weighted_accuracy = _compute_weighted_average(
        results, lambda m: m.accuracy_rate
    )
    weighted_return = _compute_weighted_average(
        results, lambda m: m.average_return
    )
    weighted_drawdown = _compute_weighted_average(
        results, lambda m: m.max_drawdown
    )
    weighted_duration = _compute_weighted_average(
        results, lambda m: m.average_duration_candles
    )

    lines.append(f"  Total Alerts:       {total_alerts_all}")
    lines.append(f"  Accuracy Rate:      {_fmt_pct(weighted_accuracy)}%")
    lines.append(f"  Average Return:     {_fmt_pct(weighted_return)}%")
    lines.append(f"  Max Drawdown:       {_fmt_pct(weighted_drawdown)}%")
    lines.append(f"  Avg Duration:       {_fmt_duration(weighted_duration)} candles")
    lines.append("")

    # Best/worst asset by accuracy
    lines.append("-" * 70)
    lines.append("BEST / WORST ASSET (by accuracy rate)")
    lines.append("-" * 70)

    assets_with_accuracy = [
        (asset, m) for asset, m in results
        if m.accuracy_rate is not None and m.total_alerts > 0
    ]

    if assets_with_accuracy:
        best = max(assets_with_accuracy, key=lambda x: x[1].accuracy_rate)  # type: ignore[arg-type]
        worst = min(assets_with_accuracy, key=lambda x: x[1].accuracy_rate)  # type: ignore[arg-type]
        lines.append(
            f"  Best:  {best[0]} — {_fmt_pct(best[1].accuracy_rate)}% accuracy "
            f"({best[1].total_alerts} alerts)"
        )
        lines.append(
            f"  Worst: {worst[0]} — {_fmt_pct(worst[1].accuracy_rate)}% accuracy "
            f"({worst[1].total_alerts} alerts)"
        )
    else:
        lines.append("  No assets with computed accuracy.")

    lines.append("")
    lines.append("=" * 70)

    return "\n".join(lines)


def _compute_weighted_average(
    results: list[tuple[str, PerformanceMetrics]],
    metric_fn: object,
) -> float | None:
    """Compute alert-count-weighted average of a metric across assets.

    Parameters
    ----------
    results : list[tuple[str, PerformanceMetrics]]
        List of (asset, metrics) tuples.
    metric_fn : callable
        Function that extracts the metric value from PerformanceMetrics.

    Returns
    -------
    float | None
        Weighted average, or None if no valid data.
    """
    total_weight = 0
    weighted_sum = 0.0

    for _, metrics in results:
        value = metric_fn(metrics)  # type: ignore[operator]
        if value is not None and metrics.total_alerts > 0:
            weighted_sum += value * metrics.total_alerts
            total_weight += metrics.total_alerts

    if total_weight == 0:
        return None
    return weighted_sum / total_weight


# --- Sweep Comparison Table ---


def format_sweep_table(
    sweep_results: list[SweepResult],
    top_n: int = 10,
) -> str:
    """Format sweep results as a comparison table showing top-N configurations.

    Parameters
    ----------
    sweep_results : list[SweepResult]
        Ranked sweep results.
    top_n : int
        Number of top configurations to display.

    Returns
    -------
    str
        ASCII-formatted sweep comparison table.

    Requirements: 6.5
    """
    if not sweep_results:
        return "No sweep results to display."

    display_results = sweep_results[:top_n]

    # Build headers: Rank, Asset, params..., key metrics
    # Determine param columns from first result
    param_keys = sorted(display_results[0].params.keys()) if display_results else []

    headers = ["Rank", "Asset"] + param_keys + [
        "Accuracy (%)",
        "Avg Return (%)",
        "Max Drawdown (%)",
    ]

    rows: list[list[str]] = []
    for result in display_results:
        row = [
            str(result.rank),
            result.asset,
        ]
        for key in param_keys:
            val = result.params.get(key, 0.0)
            row.append(_fmt_confluence(val))
        row.extend([
            _fmt_pct(result.metrics.accuracy_rate),
            _fmt_pct(result.metrics.average_return),
            _fmt_pct(result.metrics.max_drawdown),
        ])
        rows.append(row)

    # Calculate column widths
    col_widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            col_widths[i] = max(col_widths[i], len(cell))

    # Build table
    separator = "+" + "+".join("-" * (w + 2) for w in col_widths) + "+"
    header_line = "|" + "|".join(
        f" {h:<{col_widths[i]}} " for i, h in enumerate(headers)
    ) + "|"

    lines = [separator, header_line, separator]
    for row in rows:
        row_line = "|" + "|".join(
            f" {cell:<{col_widths[i]}} " for i, cell in enumerate(row)
        ) + "|"
        lines.append(row_line)
    lines.append(separator)

    return "\n".join(lines)
