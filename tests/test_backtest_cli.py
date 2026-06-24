"""Tests for the backtesting engine CLI v2 (argument parsing and validation).

Focuses on:
- Subcommand parsing (download, run, sweep, report)
- Required parameter validation
- Default values
- Invalid input handling
- Asset list parsing
- Range parsing
- Date validation
- CLI-to-settings wiring
"""

from __future__ import annotations

import argparse
import sys
from unittest.mock import patch

import pytest

from src.backtest_cli_v2 import (
    DEFAULT_ASSETS,
    _parse_assets,
    _parse_range,
    _today_str,
    _valid_date,
    build_parser,
    main,
)


# ── Parser construction tests ─────────────────────────────────────────────────


class TestBuildParser:
    """Test that the parser is constructed correctly with all subcommands."""

    def test_parser_has_four_subcommands(self):
        parser = build_parser()
        # Parse each subcommand to verify they exist
        args = parser.parse_args(["download", "--start-date", "2024-01-01"])
        assert args.command == "download"

        args = parser.parse_args(["run", "--detector", "top"])
        assert args.command == "run"

        args = parser.parse_args(["sweep", "--detector", "bottom"])
        assert args.command == "sweep"

        args = parser.parse_args(["report"])
        assert args.command == "report"

    def test_no_subcommand_sets_command_none(self):
        parser = build_parser()
        args = parser.parse_args([])
        assert args.command is None


# ── Download subcommand tests ─────────────────────────────────────────────────


class TestDownloadSubcommand:
    """Test download subcommand argument parsing."""

    def test_start_date_required(self):
        parser = build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args(["download"])

    def test_start_date_parsed(self):
        parser = build_parser()
        args = parser.parse_args(["download", "--start-date", "2024-01-01"])
        assert args.start_date == "2024-01-01"

    def test_end_date_defaults_to_none(self):
        parser = build_parser()
        args = parser.parse_args(["download", "--start-date", "2024-01-01"])
        assert args.end_date is None

    def test_end_date_parsed(self):
        parser = build_parser()
        args = parser.parse_args([
            "download", "--start-date", "2024-01-01", "--end-date", "2024-06-01"
        ])
        assert args.end_date == "2024-06-01"

    def test_assets_defaults_to_none(self):
        parser = build_parser()
        args = parser.parse_args(["download", "--start-date", "2024-01-01"])
        assert args.assets is None

    def test_assets_parsed(self):
        parser = build_parser()
        args = parser.parse_args([
            "download", "--start-date", "2024-01-01", "--assets", "ETH,BTC,SOL"
        ])
        assert args.assets == ["ETH", "BTC", "SOL"]

    def test_concurrency_default(self):
        parser = build_parser()
        args = parser.parse_args(["download", "--start-date", "2024-01-01"])
        assert args.concurrency == 3

    def test_concurrency_custom(self):
        parser = build_parser()
        args = parser.parse_args([
            "download", "--start-date", "2024-01-01", "--concurrency", "5"
        ])
        assert args.concurrency == 5

    def test_invalid_date_format_rejected(self):
        parser = build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args(["download", "--start-date", "not-a-date"])

    def test_invalid_date_format_partial(self):
        parser = build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args(["download", "--start-date", "2024-13-01"])


# ── Run subcommand tests ──────────────────────────────────────────────────────


class TestRunSubcommand:
    """Test run subcommand argument parsing."""

    def test_detector_required(self):
        parser = build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args(["run"])

    def test_detector_choices_top(self):
        parser = build_parser()
        args = parser.parse_args(["run", "--detector", "top"])
        assert args.detector == "top"

    def test_detector_choices_bottom(self):
        parser = build_parser()
        args = parser.parse_args(["run", "--detector", "bottom"])
        assert args.detector == "bottom"

    def test_detector_invalid_choice_rejected(self):
        parser = build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args(["run", "--detector", "invalid"])

    def test_assets_default_none(self):
        parser = build_parser()
        args = parser.parse_args(["run", "--detector", "top"])
        assert args.assets is None

    def test_assets_parsed(self):
        parser = build_parser()
        args = parser.parse_args(["run", "--detector", "top", "--assets", "ETH,SOL"])
        assert args.assets == ["ETH", "SOL"]

    def test_start_date_optional(self):
        parser = build_parser()
        args = parser.parse_args(["run", "--detector", "top"])
        assert args.start_date is None

    def test_end_date_optional(self):
        parser = build_parser()
        args = parser.parse_args(["run", "--detector", "top"])
        assert args.end_date is None

    def test_lookforward_default(self):
        parser = build_parser()
        args = parser.parse_args(["run", "--detector", "top"])
        assert args.lookforward == 24

    def test_lookforward_custom(self):
        parser = build_parser()
        args = parser.parse_args(["run", "--detector", "top", "--lookforward", "48"])
        assert args.lookforward == 48

    def test_output_optional(self):
        parser = build_parser()
        args = parser.parse_args(["run", "--detector", "top"])
        assert args.output is None

    def test_output_custom(self):
        parser = build_parser()
        args = parser.parse_args(["run", "--detector", "top", "--output", "out.csv"])
        assert args.output == "out.csv"


# ── Sweep subcommand tests ────────────────────────────────────────────────────


class TestSweepSubcommand:
    """Test sweep subcommand argument parsing."""

    def test_detector_required(self):
        parser = build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args(["sweep"])

    def test_detector_choices(self):
        parser = build_parser()
        args = parser.parse_args(["sweep", "--detector", "top"])
        assert args.detector == "top"

    def test_assets_default_none(self):
        parser = build_parser()
        args = parser.parse_args(["sweep", "--detector", "top"])
        assert args.assets is None

    def test_threshold_range_parsed(self):
        parser = build_parser()
        args = parser.parse_args([
            "sweep", "--detector", "top", "--threshold-range", "0.5:0.9:0.1"
        ])
        assert args.threshold_range == (0.5, 0.9, 0.1)

    def test_weight_range_parsed(self):
        parser = build_parser()
        args = parser.parse_args([
            "sweep", "--detector", "top", "--weight-range", "0.0:3.0:0.5"
        ])
        assert args.weight_range == (0.0, 3.0, 0.5)

    def test_workers_default_none(self):
        parser = build_parser()
        args = parser.parse_args(["sweep", "--detector", "top"])
        assert args.workers is None

    def test_workers_custom(self):
        parser = build_parser()
        args = parser.parse_args(["sweep", "--detector", "top", "--workers", "4"])
        assert args.workers == 4

    def test_top_n_default(self):
        parser = build_parser()
        args = parser.parse_args(["sweep", "--detector", "top"])
        assert args.top_n == 10

    def test_top_n_custom(self):
        parser = build_parser()
        args = parser.parse_args(["sweep", "--detector", "top", "--top-n", "20"])
        assert args.top_n == 20

    def test_invalid_threshold_range_format(self):
        parser = build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args(["sweep", "--detector", "top", "--threshold-range", "bad"])

    def test_invalid_threshold_range_non_numeric(self):
        parser = build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args([
                "sweep", "--detector", "top", "--threshold-range", "a:b:c"
            ])


# ── Report subcommand tests ───────────────────────────────────────────────────


class TestReportSubcommand:
    """Test report subcommand argument parsing."""

    def test_results_dir_default(self):
        parser = build_parser()
        args = parser.parse_args(["report"])
        assert args.results_dir == "data/backtest/"

    def test_results_dir_custom(self):
        parser = build_parser()
        args = parser.parse_args(["report", "--results-dir", "/tmp/results"])
        assert args.results_dir == "/tmp/results"

    def test_format_default(self):
        parser = build_parser()
        args = parser.parse_args(["report"])
        assert args.format == "table"

    def test_format_csv(self):
        parser = build_parser()
        args = parser.parse_args(["report", "--format", "csv"])
        assert args.format == "csv"

    def test_format_invalid_rejected(self):
        parser = build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args(["report", "--format", "json"])


# ── Helper function tests ─────────────────────────────────────────────────────


class TestParseRange:
    """Test the _parse_range helper function."""

    def test_valid_range(self):
        assert _parse_range("0.5:0.9:0.1") == (0.5, 0.9, 0.1)

    def test_integer_range(self):
        assert _parse_range("1:10:2") == (1.0, 10.0, 2.0)

    def test_invalid_format_too_few_parts(self):
        with pytest.raises(argparse.ArgumentTypeError, match="start:end:step"):
            _parse_range("0.5:0.9")

    def test_invalid_format_too_many_parts(self):
        with pytest.raises(argparse.ArgumentTypeError, match="start:end:step"):
            _parse_range("0.5:0.9:0.1:0.2")

    def test_non_numeric_values(self):
        with pytest.raises(argparse.ArgumentTypeError, match="numbers"):
            _parse_range("a:b:c")

    def test_negative_step_rejected(self):
        with pytest.raises(argparse.ArgumentTypeError, match="positive"):
            _parse_range("0.9:0.5:-0.1")

    def test_zero_step_rejected(self):
        with pytest.raises(argparse.ArgumentTypeError, match="positive"):
            _parse_range("0.5:0.9:0")

    def test_start_greater_than_end_rejected(self):
        with pytest.raises(argparse.ArgumentTypeError, match="Start must be <= end"):
            _parse_range("0.9:0.5:0.1")


class TestParseAssets:
    """Test the _parse_assets helper function."""

    def test_single_asset(self):
        assert _parse_assets("ETH") == ["ETH"]

    def test_multiple_assets(self):
        assert _parse_assets("ETH,BTC,SOL") == ["ETH", "BTC", "SOL"]

    def test_lowercase_converted_to_upper(self):
        assert _parse_assets("eth,btc") == ["ETH", "BTC"]

    def test_whitespace_stripped(self):
        assert _parse_assets("ETH , BTC , SOL") == ["ETH", "BTC", "SOL"]

    def test_empty_parts_filtered(self):
        assert _parse_assets("ETH,,BTC") == ["ETH", "BTC"]


class TestValidDate:
    """Test the _valid_date helper function."""

    def test_valid_date(self):
        assert _valid_date("2024-01-01") == "2024-01-01"

    def test_valid_date_end_of_year(self):
        assert _valid_date("2024-12-31") == "2024-12-31"

    def test_invalid_format(self):
        with pytest.raises(argparse.ArgumentTypeError, match="Invalid date"):
            _valid_date("01-01-2024")

    def test_invalid_month(self):
        with pytest.raises(argparse.ArgumentTypeError, match="Invalid date"):
            _valid_date("2024-13-01")

    def test_invalid_day(self):
        with pytest.raises(argparse.ArgumentTypeError, match="Invalid date"):
            _valid_date("2024-02-30")

    def test_not_a_date(self):
        with pytest.raises(argparse.ArgumentTypeError, match="Invalid date"):
            _valid_date("not-a-date")


class TestTodayStr:
    """Test the _today_str helper function."""

    def test_returns_iso_format(self):
        result = _today_str()
        # Should be YYYY-MM-DD format
        assert len(result) == 10
        assert result[4] == "-"
        assert result[7] == "-"


# ── Default assets ────────────────────────────────────────────────────────────


class TestDefaultAssets:
    """Test the default asset list."""

    def test_contains_11_assets(self):
        assert len(DEFAULT_ASSETS) == 11

    def test_contains_expected_assets(self):
        expected = {"ETH", "BTC", "SOL", "XRP", "DOGE", "XLM", "AVAX", "NEAR", "SUI", "LTC", "TRX"}
        assert set(DEFAULT_ASSETS) == expected

    def test_all_uppercase(self):
        for asset in DEFAULT_ASSETS:
            assert asset == asset.upper()


# ── Main entry point tests ────────────────────────────────────────────────────


class TestMainEntryPoint:
    """Test the main() function behavior."""

    def test_no_args_returns_nonzero(self, capsys):
        """No subcommand should print help and return 1."""
        exit_code = main([])
        assert exit_code == 1
        captured = capsys.readouterr()
        assert "Error" in captured.err or "subcommand" in captured.err

    def test_invalid_subcommand_exits(self):
        """Invalid subcommand should cause SystemExit."""
        with pytest.raises(SystemExit):
            main(["invalid_command"])


# ── Settings override tests ───────────────────────────────────────────────────


class TestSettingsOverride:
    """Test that CLI args override BacktestSettings defaults."""

    def test_lookforward_override(self):
        from src.backtest_cli_v2 import _get_settings_with_overrides

        parser = build_parser()
        args = parser.parse_args(["run", "--detector", "top", "--lookforward", "48"])
        settings = _get_settings_with_overrides(args)
        assert settings.lookforward_hours == 48

    def test_concurrency_override(self):
        from src.backtest_cli_v2 import _get_settings_with_overrides

        parser = build_parser()
        args = parser.parse_args([
            "download", "--start-date", "2024-01-01", "--concurrency", "5"
        ])
        settings = _get_settings_with_overrides(args)
        assert settings.max_concurrent_downloads == 5

    def test_workers_override(self):
        from src.backtest_cli_v2 import _get_settings_with_overrides

        parser = build_parser()
        args = parser.parse_args(["sweep", "--detector", "top", "--workers", "4"])
        settings = _get_settings_with_overrides(args)
        assert settings.sweep_workers == 4

    def test_default_settings_when_no_overrides(self):
        from src.backtest_cli_v2 import _get_settings_with_overrides

        parser = build_parser()
        args = parser.parse_args(["run", "--detector", "top"])
        settings = _get_settings_with_overrides(args)
        assert settings.lookforward_hours == 24
        assert settings.max_concurrent_downloads == 3


# ── Asset resolution tests ────────────────────────────────────────────────────


class TestResolveAssets:
    """Test asset list resolution from CLI args."""

    def test_none_assets_returns_default(self):
        from src.backtest_cli_v2 import _resolve_assets

        parser = build_parser()
        args = parser.parse_args(["run", "--detector", "top"])
        assets = _resolve_assets(args)
        assert assets == DEFAULT_ASSETS

    def test_custom_assets_returned(self):
        from src.backtest_cli_v2 import _resolve_assets

        parser = build_parser()
        args = parser.parse_args(["run", "--detector", "top", "--assets", "ETH,BTC"])
        assets = _resolve_assets(args)
        assert assets == ["ETH", "BTC"]

    def test_resolve_returns_copy_not_reference(self):
        from src.backtest_cli_v2 import _resolve_assets

        parser = build_parser()
        args = parser.parse_args(["run", "--detector", "top"])
        assets = _resolve_assets(args)
        assets.append("EXTRA")
        assert "EXTRA" not in DEFAULT_ASSETS


# ── Date validation in download handler ───────────────────────────────────────


class TestDownloadDateValidation:
    """Test that download rejects start_date > end_date (Requirement 1.3)."""

    def test_start_after_end_returns_nonzero(self):
        """Download with start_date > end_date should return exit code 1."""
        exit_code = main(["download", "--start-date", "2024-06-01", "--end-date", "2024-01-01"])
        assert exit_code == 1

    def test_start_after_end_prints_error(self, capsys):
        """Download with start_date > end_date should print error to stderr."""
        main(["download", "--start-date", "2024-06-01", "--end-date", "2024-01-01"])
        captured = capsys.readouterr()
        assert "start-date" in captured.err or "after" in captured.err

    def test_same_start_and_end_is_valid(self):
        """Download with start_date == end_date should not fail on date validation."""
        from unittest.mock import AsyncMock, patch

        mock_download = AsyncMock(return_value=[])
        with patch("src.backtest.downloader.download_candles", mock_download), \
             patch("src.backtest.downloader.download_funding_rates", mock_download):
            exit_code = main([
                "download", "--start-date", "2024-01-01", "--end-date", "2024-01-01"
            ])
        assert exit_code == 0
