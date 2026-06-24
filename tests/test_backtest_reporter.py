"""Unit tests for reporter.py — output formatting and CSV export.

Tests ASCII table formatting, CSV export for results and alerts,
report generation with weighted averages and best/worst asset,
sweep comparison table, number formatting consistency, and edge cases.

Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7, 6.8
"""

from __future__ import annotations

import csv
import os
import tempfile

import pytest

from src.backtest.data_models import AlertEvent, PerformanceMetrics, SweepResult
from src.backtest.reporter import (
    export_alerts_csv,
    export_results_csv,
    format_summary_table,
    format_sweep_table,
    generate_report,
)


# --- Helpers ---


def _make_metrics(
    total_alerts: int = 10,
    accuracy_rate: float | None = 75.0,
    false_positive_rate: float | None = 10.0,
    average_return: float | None = 3.45,
    median_return: float | None = 2.80,
    max_drawdown: float | None = 5.20,
    average_duration_candles: float | None = 8.5,
    excluded_alerts: int = 0,
) -> PerformanceMetrics:
    """Create PerformanceMetrics with sensible defaults."""
    return PerformanceMetrics(
        total_alerts=total_alerts,
        accuracy_rate=accuracy_rate,
        false_positive_rate=false_positive_rate,
        average_return=average_return,
        median_return=median_return,
        max_drawdown=max_drawdown,
        average_duration_candles=average_duration_candles,
        excluded_alerts=excluded_alerts,
    )


def _make_alert(
    timestamp: int = 1704067200000,
    asset: str = "ETH",
    direction: str = "bottom",
    confluence_score: float = 0.725,
    entry_price: float = 2290.50,
    exit_timestamp: int | None = None,
    exit_price: float | None = None,
) -> AlertEvent:
    """Create an AlertEvent with sensible defaults."""
    return AlertEvent(
        timestamp=timestamp,
        asset=asset,
        direction=direction,
        confluence_score=confluence_score,
        signal_strengths={"rsi": 0.8, "volume": 0.6},
        entry_price=entry_price,
        exit_timestamp=exit_timestamp,
        exit_price=exit_price,
    )


def _make_sweep_result(
    rank: int = 1,
    asset: str = "ETH",
    params: dict | None = None,
    accuracy_rate: float = 80.0,
    average_return: float = 4.5,
    max_drawdown: float = 3.2,
) -> SweepResult:
    """Create a SweepResult with sensible defaults."""
    if params is None:
        params = {"confluence_threshold": 0.65, "exit_threshold": 0.30}
    return SweepResult(
        params=params,
        metrics=_make_metrics(
            accuracy_rate=accuracy_rate,
            average_return=average_return,
            max_drawdown=max_drawdown,
        ),
        asset=asset,
        rank=rank,
    )


# --- Test format_summary_table ---


class TestFormatSummaryTable:
    """Requirement 6.1: ASCII-formatted summary table."""

    def test_basic_table_structure(self) -> None:
        """Table has proper ASCII structure with separators and headers."""
        results = [("ETH", _make_metrics())]
        table = format_summary_table(results)

        assert "+" in table  # separators
        assert "|" in table  # column delimiters
        assert "Asset" in table
        assert "Total Alerts" in table
        assert "Accuracy (%)" in table
        assert "Avg Return (%)" in table
        assert "Max Drawdown (%)" in table
        assert "Avg Duration" in table

    def test_single_asset_row(self) -> None:
        """Single asset displays correctly in table."""
        results = [("ETH", _make_metrics(total_alerts=15, accuracy_rate=73.33))]
        table = format_summary_table(results)

        assert "ETH" in table
        assert "15" in table
        assert "73.33" in table

    def test_multiple_assets(self) -> None:
        """Multiple assets each get their own row."""
        results = [
            ("ETH", _make_metrics(total_alerts=15)),
            ("BTC", _make_metrics(total_alerts=8)),
            ("SOL", _make_metrics(total_alerts=12)),
        ]
        table = format_summary_table(results)

        assert "ETH" in table
        assert "BTC" in table
        assert "SOL" in table

    def test_empty_results(self) -> None:
        """Empty results list returns informative message."""
        table = format_summary_table([])
        assert "No results" in table

    def test_zero_alerts_message(self) -> None:
        """All assets with zero alerts shows appropriate message."""
        results = [
            ("ETH", _make_metrics(total_alerts=0, accuracy_rate=None)),
            ("BTC", _make_metrics(total_alerts=0, accuracy_rate=None)),
        ]
        table = format_summary_table(results)
        assert "No alerts were triggered" in table

    def test_none_values_display_na(self) -> None:
        """None metric values display as 'N/A'."""
        results = [(
            "ETH",
            _make_metrics(
                total_alerts=0,
                accuracy_rate=None,
                average_return=None,
                max_drawdown=None,
                average_duration_candles=None,
            ),
        )]
        # When total_alerts is 0 for all, we get the zero-alerts message
        # Let's test with one asset having alerts and one without
        results2 = [
            ("ETH", _make_metrics(total_alerts=5, accuracy_rate=None, average_return=None)),
            ("BTC", _make_metrics(total_alerts=3, accuracy_rate=80.0)),
        ]
        table = format_summary_table(results2)
        assert "N/A" in table


class TestNumberFormatting:
    """Requirement 6.4: consistent number formatting."""

    def test_percentage_two_decimals(self) -> None:
        """Percentages formatted with exactly 2 decimal places."""
        results = [("ETH", _make_metrics(accuracy_rate=73.333333))]
        table = format_summary_table(results)
        assert "73.33" in table

    def test_percentage_trailing_zeros(self) -> None:
        """Percentages maintain trailing zeros."""
        results = [("ETH", _make_metrics(accuracy_rate=50.0))]
        table = format_summary_table(results)
        assert "50.00" in table

    def test_duration_one_decimal(self) -> None:
        """Duration formatted with 1 decimal place."""
        results = [("ETH", _make_metrics(average_duration_candles=8.5))]
        table = format_summary_table(results)
        assert "8.5" in table


# --- Test export_results_csv ---


class TestExportResultsCsv:
    """Requirement 6.2: CSV export for results."""

    def test_creates_csv_with_headers(self) -> None:
        """CSV file is created with correct headers."""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "results.csv")
            results = [("ETH", _make_metrics())]
            export_results_csv(results, path)

            assert os.path.exists(path)
            with open(path, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                assert "asset" in reader.fieldnames
                assert "total_alerts" in reader.fieldnames
                assert "accuracy_rate" in reader.fieldnames
                assert "max_drawdown" in reader.fieldnames

    def test_writes_data_rows(self) -> None:
        """CSV contains correct data for each asset."""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "results.csv")
            results = [
                ("ETH", _make_metrics(total_alerts=15, accuracy_rate=73.33)),
                ("BTC", _make_metrics(total_alerts=8, accuracy_rate=80.0)),
            ]
            export_results_csv(results, path)

            with open(path, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                rows = list(reader)

            assert len(rows) == 2
            assert rows[0]["asset"] == "ETH"
            assert rows[0]["total_alerts"] == "15"
            assert rows[0]["accuracy_rate"] == "73.33"
            assert rows[1]["asset"] == "BTC"

    def test_empty_results_headers_only(self) -> None:
        """Empty results writes headers-only CSV."""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "results.csv")
            export_results_csv([], path)

            with open(path, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                rows = list(reader)

            assert len(rows) == 0
            # But file exists with headers
            assert os.path.exists(path)

    def test_creates_output_directory(self) -> None:
        """Creates output directory including parents if it doesn't exist."""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "nested", "deep", "results.csv")
            results = [("ETH", _make_metrics())]
            export_results_csv(results, path)

            assert os.path.exists(path)

    def test_none_values_in_csv(self) -> None:
        """None values are written as 'N/A' in CSV."""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "results.csv")
            results = [("ETH", _make_metrics(accuracy_rate=None, average_return=None))]
            export_results_csv(results, path)

            with open(path, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                rows = list(reader)

            assert rows[0]["accuracy_rate"] == "N/A"
            assert rows[0]["average_return"] == "N/A"


# --- Test export_alerts_csv ---


class TestExportAlertsCsv:
    """Requirement 6.6: alert event details CSV export."""

    def test_creates_csv_with_headers(self) -> None:
        """Alerts CSV has correct headers."""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "alerts.csv")
            alerts = [_make_alert()]
            export_alerts_csv(alerts, path)

            with open(path, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                assert "timestamp" in reader.fieldnames
                assert "asset" in reader.fieldnames
                assert "direction" in reader.fieldnames
                assert "confluence_score" in reader.fieldnames
                assert "entry_price" in reader.fieldnames

    def test_writes_alert_data(self) -> None:
        """Alert data is written correctly."""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "alerts.csv")
            alert = _make_alert(
                asset="ETH",
                direction="bottom",
                confluence_score=0.725,
                entry_price=2290.50,
            )
            export_alerts_csv([alert], path)

            with open(path, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                rows = list(reader)

            assert len(rows) == 1
            assert rows[0]["asset"] == "ETH"
            assert rows[0]["direction"] == "bottom"
            assert rows[0]["confluence_score"] == "0.725"
            assert rows[0]["entry_price"] == "2290.50"

    def test_empty_alerts_headers_only(self) -> None:
        """Empty alerts list writes headers-only CSV."""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "alerts.csv")
            export_alerts_csv([], path)

            with open(path, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                rows = list(reader)

            assert len(rows) == 0
            assert os.path.exists(path)

    def test_creates_output_directory(self) -> None:
        """Creates output directory for alerts CSV."""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "sub", "dir", "alerts.csv")
            export_alerts_csv([_make_alert()], path)
            assert os.path.exists(path)

    def test_alert_with_exit(self) -> None:
        """Alert with exit data includes exit fields."""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "alerts.csv")
            alert = _make_alert(
                exit_timestamp=1704081600000,
                exit_price=2350.75,
            )
            export_alerts_csv([alert], path)

            with open(path, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                rows = list(reader)

            assert rows[0]["exit_timestamp"] == "1704081600000"
            assert rows[0]["exit_price"] == "2350.75"

    def test_alert_without_exit(self) -> None:
        """Alert without exit has empty exit fields."""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "alerts.csv")
            alert = _make_alert(exit_timestamp=None, exit_price=None)
            export_alerts_csv([alert], path)

            with open(path, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                rows = list(reader)

            assert rows[0]["exit_timestamp"] == ""
            assert rows[0]["exit_price"] == ""


# --- Test generate_report ---


class TestGenerateReport:
    """Requirement 6.3: comprehensive report generation."""

    def test_report_contains_per_asset_table(self) -> None:
        """Report includes per-asset metrics table."""
        results = [
            ("ETH", _make_metrics(total_alerts=15, accuracy_rate=73.33)),
            ("BTC", _make_metrics(total_alerts=8, accuracy_rate=80.0)),
        ]
        report = generate_report(results)

        assert "ETH" in report
        assert "BTC" in report
        assert "BACKTEST PERFORMANCE REPORT" in report

    def test_report_contains_overall_metrics(self) -> None:
        """Report includes overall weighted averages section."""
        results = [
            ("ETH", _make_metrics(total_alerts=10, accuracy_rate=70.0, average_return=3.0)),
            ("BTC", _make_metrics(total_alerts=5, accuracy_rate=80.0, average_return=5.0)),
        ]
        report = generate_report(results)

        assert "OVERALL METRICS" in report
        assert "weighted" in report.lower()

    def test_report_weighted_average_accuracy(self) -> None:
        """Overall accuracy is alert-count-weighted average."""
        results = [
            ("ETH", _make_metrics(total_alerts=10, accuracy_rate=70.0)),
            ("BTC", _make_metrics(total_alerts=10, accuracy_rate=80.0)),
        ]
        report = generate_report(results)

        # Weighted avg = (70*10 + 80*10) / 20 = 75.0
        assert "75.00" in report

    def test_report_best_worst_asset(self) -> None:
        """Report identifies best and worst asset by accuracy."""
        results = [
            ("ETH", _make_metrics(total_alerts=10, accuracy_rate=60.0)),
            ("BTC", _make_metrics(total_alerts=8, accuracy_rate=90.0)),
            ("SOL", _make_metrics(total_alerts=5, accuracy_rate=75.0)),
        ]
        report = generate_report(results)

        assert "Best" in report
        assert "Worst" in report
        assert "BTC" in report  # best
        assert "ETH" in report  # worst

    def test_report_empty_results(self) -> None:
        """Empty results returns informative message."""
        report = generate_report([])
        assert "No results" in report

    def test_report_zero_alerts(self) -> None:
        """All zero alerts returns appropriate message."""
        results = [
            ("ETH", _make_metrics(total_alerts=0, accuracy_rate=None)),
        ]
        report = generate_report(results)
        assert "No alerts were triggered" in report


# --- Test format_sweep_table ---


class TestFormatSweepTable:
    """Requirement 6.5: sweep comparison table."""

    def test_basic_sweep_table(self) -> None:
        """Sweep table displays ranked configurations."""
        results = [
            _make_sweep_result(rank=1, accuracy_rate=85.0),
            _make_sweep_result(rank=2, accuracy_rate=80.0),
            _make_sweep_result(rank=3, accuracy_rate=75.0),
        ]
        table = format_sweep_table(results)

        assert "Rank" in table
        assert "Asset" in table
        assert "Accuracy (%)" in table
        assert "1" in table
        assert "2" in table
        assert "3" in table

    def test_sweep_table_top_n(self) -> None:
        """Only top-N results are displayed."""
        results = [_make_sweep_result(rank=i) for i in range(1, 20)]
        table = format_sweep_table(results, top_n=5)

        # Should only show ranks 1-5
        lines = table.split("\n")
        # Count data rows (excluding separators and header)
        data_rows = [l for l in lines if l.startswith("|") and "Rank" not in l]
        assert len(data_rows) == 5

    def test_sweep_table_empty(self) -> None:
        """Empty sweep results returns message."""
        table = format_sweep_table([])
        assert "No sweep results" in table

    def test_sweep_table_shows_params(self) -> None:
        """Sweep table includes parameter columns."""
        results = [
            _make_sweep_result(
                rank=1,
                params={"confluence_threshold": 0.70, "exit_threshold": 0.35},
            ),
        ]
        table = format_sweep_table(results)

        assert "confluence_threshold" in table
        assert "exit_threshold" in table
        # Confluence scores formatted with 3 decimal places
        assert "0.700" in table
        assert "0.350" in table


# --- Test directory creation ---


class TestDirectoryCreation:
    """Requirement 6.8: create output directory if it doesn't exist."""

    def test_nested_directory_creation_results(self) -> None:
        """Creates deeply nested directories for results CSV."""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "a", "b", "c", "results.csv")
            export_results_csv([("ETH", _make_metrics())], path)
            assert os.path.exists(path)

    def test_nested_directory_creation_alerts(self) -> None:
        """Creates deeply nested directories for alerts CSV."""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "x", "y", "z", "alerts.csv")
            export_alerts_csv([_make_alert()], path)
            assert os.path.exists(path)
