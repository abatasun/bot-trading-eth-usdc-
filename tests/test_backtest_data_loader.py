"""Unit tests for the backtesting data loader module.

Tests CSV loading, validation, and error handling for candle and funding rate data.
"""

import os
import tempfile
from pathlib import Path

import pytest

from src.backtest.data_loader import (
    ValidationError,
    load_candles,
    load_funding_rates,
    validate_candles,
)
from src.backtest.data_models import CandleData, FundingData


# --- Fixtures ---


@pytest.fixture
def valid_candle_csv(tmp_path: Path) -> str:
    """Create a valid candle CSV file."""
    content = (
        "timestamp,open,high,low,close,volume\n"
        "1704067200000,2280.50,2295.00,2270.10,2290.30,15234.5\n"
        "1704081600000,2290.30,2310.00,2285.00,2305.00,12000.0\n"
        "1704096000000,2305.00,2320.00,2300.00,2315.50,18000.0\n"
    )
    filepath = tmp_path / "test_candles.csv"
    filepath.write_text(content, encoding="utf-8")
    return str(filepath)


@pytest.fixture
def valid_funding_csv(tmp_path: Path) -> str:
    """Create a valid funding rate CSV file."""
    content = (
        "timestamp,funding_rate,mark_price\n"
        "1704067200000,0.0001,2290.50\n"
        "1704096000000,0.0002,2305.00\n"
        "1704124800000,-0.0001,2310.00\n"
    )
    filepath = tmp_path / "test_funding.csv"
    filepath.write_text(content, encoding="utf-8")
    return str(filepath)


# --- load_candles tests ---


class TestLoadCandles:
    def test_load_valid_csv(self, valid_candle_csv: str):
        """Test loading a valid candle CSV file."""
        candles = load_candles(valid_candle_csv)
        assert len(candles) == 3
        assert candles[0].timestamp == 1704067200000
        assert candles[0].open == 2280.50
        assert candles[0].high == 2295.00
        assert candles[0].low == 2270.10
        assert candles[0].close == 2290.30
        assert candles[0].volume == 15234.5

    def test_load_csv_with_crlf(self, tmp_path: Path):
        """Test loading CSV with Windows CRLF line endings (Requirement 8.6)."""
        content = (
            "timestamp,open,high,low,close,volume\r\n"
            "1704067200000,2280.50,2295.00,2270.10,2290.30,15234.5\r\n"
            "1704081600000,2290.30,2310.00,2285.00,2305.00,12000.0\r\n"
        )
        filepath = tmp_path / "crlf_candles.csv"
        filepath.write_bytes(content.encode("utf-8"))
        candles = load_candles(str(filepath))
        assert len(candles) == 2
        assert candles[0].timestamp == 1704067200000
        assert candles[1].timestamp == 1704081600000

    def test_load_csv_with_lf(self, tmp_path: Path):
        """Test loading CSV with Unix LF line endings (Requirement 8.6)."""
        content = (
            "timestamp,open,high,low,close,volume\n"
            "1704067200000,2280.50,2295.00,2270.10,2290.30,15234.5\n"
            "1704081600000,2290.30,2310.00,2285.00,2305.00,12000.0\n"
        )
        filepath = tmp_path / "lf_candles.csv"
        filepath.write_bytes(content.encode("utf-8"))
        candles = load_candles(str(filepath))
        assert len(candles) == 2

    def test_file_not_found(self):
        """Test FileNotFoundError for missing file."""
        with pytest.raises(FileNotFoundError):
            load_candles("/nonexistent/path/candles.csv")

    def test_non_monotonic_timestamps_raises(self, tmp_path: Path):
        """Test ValidationError for non-monotonic timestamps (Requirement 8.4)."""
        content = (
            "timestamp,open,high,low,close,volume\n"
            "1704081600000,2280.50,2295.00,2270.10,2290.30,15234.5\n"
            "1704067200000,2290.30,2310.00,2285.00,2305.00,12000.0\n"
        )
        filepath = tmp_path / "bad_ts.csv"
        filepath.write_text(content, encoding="utf-8")
        with pytest.raises(ValidationError, match="Non-monotonic timestamp"):
            load_candles(str(filepath))

    def test_duplicate_timestamps_raises(self, tmp_path: Path):
        """Test ValidationError for duplicate timestamps (Requirement 8.1)."""
        content = (
            "timestamp,open,high,low,close,volume\n"
            "1704067200000,2280.50,2295.00,2270.10,2290.30,15234.5\n"
            "1704067200000,2290.30,2310.00,2285.00,2305.00,12000.0\n"
        )
        filepath = tmp_path / "dup_ts.csv"
        filepath.write_text(content, encoding="utf-8")
        with pytest.raises(ValidationError, match="Duplicate timestamp"):
            load_candles(str(filepath))

    def test_negative_open_raises(self, tmp_path: Path):
        """Test ValidationError for negative open price (Requirement 8.1)."""
        content = (
            "timestamp,open,high,low,close,volume\n"
            "1704067200000,-100.0,2295.00,2270.10,2290.30,15234.5\n"
        )
        filepath = tmp_path / "neg_open.csv"
        filepath.write_text(content, encoding="utf-8")
        with pytest.raises(ValidationError, match="open price must be positive"):
            load_candles(str(filepath))

    def test_negative_volume_raises(self, tmp_path: Path):
        """Test ValidationError for negative volume (Requirement 8.1)."""
        content = (
            "timestamp,open,high,low,close,volume\n"
            "1704067200000,2280.50,2295.00,2270.10,2290.30,-100.0\n"
        )
        filepath = tmp_path / "neg_vol.csv"
        filepath.write_text(content, encoding="utf-8")
        with pytest.raises(ValidationError, match="volume must be non-negative"):
            load_candles(str(filepath))

    def test_ohlcv_constraint_low_gt_open_raises(self, tmp_path: Path):
        """Test ValidationError when low > open (Requirement 8.3)."""
        content = (
            "timestamp,open,high,low,close,volume\n"
            "1704067200000,2280.50,2295.00,2285.00,2290.30,15234.5\n"
        )
        filepath = tmp_path / "bad_ohlcv.csv"
        filepath.write_text(content, encoding="utf-8")
        with pytest.raises(ValidationError, match="low.*> open"):
            load_candles(str(filepath))

    def test_ohlcv_constraint_open_gt_high_raises(self, tmp_path: Path):
        """Test ValidationError when open > high (Requirement 8.3)."""
        content = (
            "timestamp,open,high,low,close,volume\n"
            "1704067200000,2300.00,2295.00,2270.10,2290.30,15234.5\n"
        )
        filepath = tmp_path / "open_gt_high.csv"
        filepath.write_text(content, encoding="utf-8")
        with pytest.raises(ValidationError, match="open.*> high"):
            load_candles(str(filepath))

    def test_ohlcv_constraint_close_gt_high_raises(self, tmp_path: Path):
        """Test ValidationError when close > high (Requirement 8.3)."""
        content = (
            "timestamp,open,high,low,close,volume\n"
            "1704067200000,2280.50,2295.00,2270.10,2300.00,15234.5\n"
        )
        filepath = tmp_path / "close_gt_high.csv"
        filepath.write_text(content, encoding="utf-8")
        with pytest.raises(ValidationError, match="close.*> high"):
            load_candles(str(filepath))

    def test_zero_volume_is_valid(self, tmp_path: Path):
        """Test that volume=0 is valid (volume >= 0)."""
        content = (
            "timestamp,open,high,low,close,volume\n"
            "1704067200000,2280.50,2295.00,2270.10,2290.30,0.0\n"
        )
        filepath = tmp_path / "zero_vol.csv"
        filepath.write_text(content, encoding="utf-8")
        candles = load_candles(str(filepath))
        assert len(candles) == 1
        assert candles[0].volume == 0.0

    def test_supports_ts_column_name(self, tmp_path: Path):
        """Test that 'ts' column name is supported as alternative to 'timestamp'."""
        content = (
            "ts,open,high,low,close,volume\n"
            "1704067200000,2280.50,2295.00,2270.10,2290.30,15234.5\n"
        )
        filepath = tmp_path / "ts_col.csv"
        filepath.write_text(content, encoding="utf-8")
        candles = load_candles(str(filepath))
        assert len(candles) == 1
        assert candles[0].timestamp == 1704067200000

    def test_empty_csv_returns_empty_list(self, tmp_path: Path):
        """Test that a CSV with only headers returns empty list."""
        content = "timestamp,open,high,low,close,volume\n"
        filepath = tmp_path / "empty.csv"
        filepath.write_text(content, encoding="utf-8")
        candles = load_candles(str(filepath))
        assert candles == []


# --- load_funding_rates tests ---


class TestLoadFundingRates:
    def test_load_valid_csv(self, valid_funding_csv: str):
        """Test loading a valid funding rate CSV file."""
        rates = load_funding_rates(valid_funding_csv)
        assert len(rates) == 3
        assert rates[0].timestamp == 1704067200000
        assert rates[0].funding_rate == 0.0001
        assert rates[0].mark_price == 2290.50

    def test_file_not_found(self):
        """Test FileNotFoundError for missing file."""
        with pytest.raises(FileNotFoundError):
            load_funding_rates("/nonexistent/path/funding.csv")

    def test_funding_rate_out_of_bounds_raises(self, tmp_path: Path):
        """Test ValidationError for funding rate > 0.1 (Requirement 8.5)."""
        content = (
            "timestamp,funding_rate,mark_price\n"
            "1704067200000,0.15,2290.50\n"
        )
        filepath = tmp_path / "bad_rate.csv"
        filepath.write_text(content, encoding="utf-8")
        with pytest.raises(ValidationError, match="outside bounds"):
            load_funding_rates(str(filepath))

    def test_funding_rate_negative_out_of_bounds_raises(self, tmp_path: Path):
        """Test ValidationError for funding rate < -0.1 (Requirement 8.5)."""
        content = (
            "timestamp,funding_rate,mark_price\n"
            "1704067200000,-0.15,2290.50\n"
        )
        filepath = tmp_path / "bad_neg_rate.csv"
        filepath.write_text(content, encoding="utf-8")
        with pytest.raises(ValidationError, match="outside bounds"):
            load_funding_rates(str(filepath))

    def test_non_monotonic_timestamps_raises(self, tmp_path: Path):
        """Test ValidationError for non-monotonic timestamps (Requirement 8.5)."""
        content = (
            "timestamp,funding_rate,mark_price\n"
            "1704096000000,0.0001,2290.50\n"
            "1704067200000,0.0002,2305.00\n"
        )
        filepath = tmp_path / "bad_ts_funding.csv"
        filepath.write_text(content, encoding="utf-8")
        with pytest.raises(ValidationError, match="Non-monotonic funding rate timestamp"):
            load_funding_rates(str(filepath))

    def test_boundary_funding_rates_valid(self, tmp_path: Path):
        """Test that funding rates at exact bounds (-0.1, 0.1) are valid."""
        content = (
            "timestamp,funding_rate,mark_price\n"
            "1704067200000,-0.1,2290.50\n"
            "1704096000000,0.1,2305.00\n"
        )
        filepath = tmp_path / "boundary_rate.csv"
        filepath.write_text(content, encoding="utf-8")
        rates = load_funding_rates(str(filepath))
        assert len(rates) == 2
        assert rates[0].funding_rate == -0.1
        assert rates[1].funding_rate == 0.1

    def test_crlf_line_endings(self, tmp_path: Path):
        """Test loading funding CSV with CRLF line endings (Requirement 8.6)."""
        content = (
            "timestamp,funding_rate,mark_price\r\n"
            "1704067200000,0.0001,2290.50\r\n"
            "1704096000000,0.0002,2305.00\r\n"
        )
        filepath = tmp_path / "crlf_funding.csv"
        filepath.write_bytes(content.encode("utf-8"))
        rates = load_funding_rates(str(filepath))
        assert len(rates) == 2


# --- validate_candles tests ---


class TestValidateCandles:
    def test_no_warnings_for_valid_data(self):
        """Test that valid data produces no warnings."""
        candles = [
            CandleData(1704067200000, 2280.50, 2295.00, 2270.10, 2290.30, 15234.5),
            CandleData(1704081600000, 2290.30, 2310.00, 2285.00, 2305.00, 12000.0),
            CandleData(1704096000000, 2305.00, 2320.00, 2300.00, 2315.50, 18000.0),
        ]
        warnings = validate_candles(candles)
        assert warnings == []

    def test_gap_warning(self):
        """Test warning for gap > 8 hours (Requirement 8.2)."""
        # 4H interval = 14_400_000 ms, gap > 28_800_000 ms triggers warning
        candles = [
            CandleData(1704067200000, 2280.50, 2295.00, 2270.10, 2290.30, 15234.5),
            # Gap of 12 hours (43_200_000 ms)
            CandleData(1704110400000, 2290.30, 2310.00, 2285.00, 2305.00, 12000.0),
        ]
        warnings = validate_candles(candles)
        assert len(warnings) == 1
        assert "12.0 hours" in warnings[0]

    def test_no_gap_warning_for_normal_interval(self):
        """Test no warning for normal 4H interval."""
        # 4H = 14_400_000 ms
        candles = [
            CandleData(1704067200000, 2280.50, 2295.00, 2270.10, 2290.30, 15234.5),
            CandleData(1704081600000, 2290.30, 2310.00, 2285.00, 2305.00, 12000.0),
        ]
        warnings = validate_candles(candles)
        assert warnings == []

    def test_empty_list_no_warnings(self):
        """Test that empty list produces no warnings."""
        warnings = validate_candles([])
        assert warnings == []

    def test_single_candle_no_warnings(self):
        """Test that single candle produces no warnings."""
        candles = [
            CandleData(1704067200000, 2280.50, 2295.00, 2270.10, 2290.30, 15234.5),
        ]
        warnings = validate_candles(candles)
        assert warnings == []

    def test_exactly_8_hour_gap_no_warning(self):
        """Test that exactly 8 hour gap does NOT trigger warning (must be > 8h)."""
        # 8 hours = 28_800_000 ms
        candles = [
            CandleData(1704067200000, 2280.50, 2295.00, 2270.10, 2290.30, 15234.5),
            CandleData(1704096000000, 2290.30, 2310.00, 2285.00, 2305.00, 12000.0),
        ]
        warnings = validate_candles(candles)
        assert warnings == []

    def test_multiple_gaps(self):
        """Test multiple gap warnings."""
        candles = [
            CandleData(1704067200000, 2280.50, 2295.00, 2270.10, 2290.30, 15234.5),
            # 12h gap
            CandleData(1704110400000, 2290.30, 2310.00, 2285.00, 2305.00, 12000.0),
            # 24h gap
            CandleData(1704196800000, 2305.00, 2320.00, 2300.00, 2315.50, 18000.0),
        ]
        warnings = validate_candles(candles)
        assert len(warnings) == 2
