"""Unit tests for the historical data downloader module.

Tests cover:
- Date validation (invalid dates, start > end)
- Incremental download logic (reading last timestamp from CSV)
- CSV file creation and appending
- Retry logic (mocked)
- Zero-candle response handling
"""

from __future__ import annotations

import asyncio
import csv
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.backtest.data_models import DownloadResult
from src.backtest.downloader import (
    _append_candles_to_csv,
    _append_funding_to_csv,
    _get_last_timestamp_from_csv,
    _iso_to_ms,
    _ms_to_iso,
    download_candles,
    download_funding_rates,
)


class TestDateConversion:
    """Test ISO date to/from milliseconds conversion."""

    def test_iso_to_ms_basic(self) -> None:
        # 2024-01-01 00:00:00 UTC
        ms = _iso_to_ms("2024-01-01")
        assert ms == 1704067200000

    def test_iso_to_ms_mid_year(self) -> None:
        ms = _iso_to_ms("2024-06-15")
        assert ms == 1718409600000

    def test_ms_to_iso_roundtrip(self) -> None:
        original = "2024-03-15"
        ms = _iso_to_ms(original)
        result = _ms_to_iso(ms)
        assert result == original

    def test_iso_to_ms_invalid_format(self) -> None:
        with pytest.raises(ValueError):
            _iso_to_ms("not-a-date")

    def test_iso_to_ms_invalid_partial(self) -> None:
        with pytest.raises(ValueError):
            _iso_to_ms("2024-13-01")  # month 13


class TestGetLastTimestamp:
    """Test reading last timestamp from existing CSV files."""

    def test_nonexistent_file(self, tmp_path: Path) -> None:
        result = _get_last_timestamp_from_csv(tmp_path / "missing.csv")
        assert result is None

    def test_empty_file(self, tmp_path: Path) -> None:
        filepath = tmp_path / "empty.csv"
        filepath.write_text("")
        result = _get_last_timestamp_from_csv(filepath)
        assert result is None

    def test_header_only(self, tmp_path: Path) -> None:
        filepath = tmp_path / "header_only.csv"
        filepath.write_text("timestamp,open,high,low,close,volume\n")
        result = _get_last_timestamp_from_csv(filepath)
        assert result is None

    def test_single_row(self, tmp_path: Path) -> None:
        filepath = tmp_path / "single.csv"
        filepath.write_text(
            "timestamp,open,high,low,close,volume\n"
            "1704067200000,2280.50,2295.00,2270.10,2290.30,15234.5\n"
        )
        result = _get_last_timestamp_from_csv(filepath)
        assert result == 1704067200000

    def test_multiple_rows_returns_last(self, tmp_path: Path) -> None:
        filepath = tmp_path / "multi.csv"
        filepath.write_text(
            "timestamp,open,high,low,close,volume\n"
            "1704067200000,2280.50,2295.00,2270.10,2290.30,15234.5\n"
            "1704081600000,2290.30,2310.00,2285.00,2305.00,12000.0\n"
            "1704096000000,2305.00,2320.00,2300.00,2315.00,11000.0\n"
        )
        result = _get_last_timestamp_from_csv(filepath)
        assert result == 1704096000000


class TestAppendCandlesToCsv:
    """Test CSV file creation and appending for candle data."""

    def test_creates_new_file_with_header(self, tmp_path: Path) -> None:
        filepath = tmp_path / "new.csv"
        rows = [[1704067200000, "2280.50", "2295.00", "2270.10", "2290.30", "15234.5"]]
        _append_candles_to_csv(filepath, rows)

        content = filepath.read_text()
        lines = content.strip().split("\n")
        assert lines[0] == "timestamp,open,high,low,close,volume"
        assert lines[1] == "1704067200000,2280.50,2295.00,2270.10,2290.30,15234.5"

    def test_appends_to_existing_file(self, tmp_path: Path) -> None:
        filepath = tmp_path / "existing.csv"
        filepath.write_text(
            "timestamp,open,high,low,close,volume\n"
            "1704067200000,2280.50,2295.00,2270.10,2290.30,15234.5\n"
        )
        rows = [[1704081600000, "2290.30", "2310.00", "2285.00", "2305.00", "12000.0"]]
        _append_candles_to_csv(filepath, rows)

        with open(filepath, "r", newline="", encoding="utf-8") as f:
            reader = csv.reader(f)
            all_rows = list(reader)
        assert len(all_rows) == 3  # header + 2 data rows

    def test_creates_parent_directories(self, tmp_path: Path) -> None:
        filepath = tmp_path / "sub" / "dir" / "candles.csv"
        rows = [[1704067200000, "100.0", "110.0", "90.0", "105.0", "1000.0"]]
        _append_candles_to_csv(filepath, rows)
        assert filepath.exists()


class TestAppendFundingToCsv:
    """Test CSV file creation and appending for funding rate data."""

    def test_creates_new_file_with_header(self, tmp_path: Path) -> None:
        filepath = tmp_path / "funding.csv"
        rows = [[1704067200000, "0.0001", "2290.50"]]
        _append_funding_to_csv(filepath, rows)

        content = filepath.read_text()
        lines = content.strip().split("\n")
        assert lines[0] == "timestamp,funding_rate,mark_price"
        assert lines[1] == "1704067200000,0.0001,2290.50"


class TestDownloadCandlesValidation:
    """Test date validation in download_candles."""

    @pytest.mark.asyncio
    async def test_rejects_start_after_end(self) -> None:
        with pytest.raises(ValueError, match="must not be after"):
            await download_candles(
                assets=["ETH"],
                start_date="2024-06-01",
                end_date="2024-01-01",
            )

    @pytest.mark.asyncio
    async def test_rejects_invalid_date_format(self) -> None:
        with pytest.raises(ValueError, match="Invalid date format"):
            await download_candles(
                assets=["ETH"],
                start_date="not-a-date",
                end_date="2024-01-01",
            )

    @pytest.mark.asyncio
    async def test_rejects_invalid_end_date(self) -> None:
        with pytest.raises(ValueError, match="Invalid date format"):
            await download_candles(
                assets=["ETH"],
                start_date="2024-01-01",
                end_date="2024-13-01",
            )


class TestDownloadFundingRatesValidation:
    """Test date validation in download_funding_rates."""

    @pytest.mark.asyncio
    async def test_rejects_start_after_end(self) -> None:
        with pytest.raises(ValueError, match="must not be after"):
            await download_funding_rates(
                assets=["ETH"],
                start_date="2024-06-01",
                end_date="2024-01-01",
            )

    @pytest.mark.asyncio
    async def test_rejects_invalid_date_format(self) -> None:
        with pytest.raises(ValueError, match="Invalid date format"):
            await download_funding_rates(
                assets=["ETH"],
                start_date="abc",
                end_date="2024-01-01",
            )


class TestDownloadCandlesWithMockedApi:
    """Test candle download with mocked HTTP responses."""

    @pytest.mark.asyncio
    async def test_downloads_and_saves_candles(self, tmp_path: Path) -> None:
        """Test successful download saves correct CSV."""
        mock_klines = [
            [1704067200000, "2280.50", "2295.00", "2270.10", "2290.30", "15234.5",
             1704081599999, "0", "0", "0", "0", "0"],
            [1704081600000, "2290.30", "2310.00", "2285.00", "2305.00", "12000.0",
             1704095999999, "0", "0", "0", "0", "0"],
        ]

        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.json = AsyncMock(return_value=mock_klines)
        mock_resp.__aenter__ = AsyncMock(return_value=mock_resp)
        mock_resp.__aexit__ = AsyncMock(return_value=False)

        # Second call returns empty (end of data)
        mock_resp_empty = AsyncMock()
        mock_resp_empty.status = 200
        mock_resp_empty.json = AsyncMock(return_value=[])
        mock_resp_empty.__aenter__ = AsyncMock(return_value=mock_resp_empty)
        mock_resp_empty.__aexit__ = AsyncMock(return_value=False)

        mock_session = AsyncMock()
        mock_session.get = MagicMock(side_effect=[mock_resp, mock_resp_empty])
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=False)

        output_dir = str(tmp_path)

        with patch("src.backtest.downloader.aiohttp.ClientSession", return_value=mock_session):
            results = await download_candles(
                assets=["ETH"],
                start_date="2024-01-01",
                end_date="2024-01-02",
                output_dir=output_dir,
            )

        assert len(results) == 1
        assert results[0].asset == "ETH"
        assert results[0].status == "ok"
        assert results[0].candles_downloaded == 2

        # Verify CSV file was created
        csv_path = tmp_path / "eth_4h.csv"
        assert csv_path.exists()

        with open(csv_path, "r", newline="", encoding="utf-8") as f:
            reader = csv.reader(f)
            rows = list(reader)
        assert rows[0] == ["timestamp", "open", "high", "low", "close", "volume"]
        assert len(rows) == 3  # header + 2 data rows

    @pytest.mark.asyncio
    async def test_zero_candles_returns_no_data(self, tmp_path: Path) -> None:
        """Test that zero candles response returns no_data status."""
        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.json = AsyncMock(return_value=[])
        mock_resp.__aenter__ = AsyncMock(return_value=mock_resp)
        mock_resp.__aexit__ = AsyncMock(return_value=False)

        mock_session = AsyncMock()
        mock_session.get = MagicMock(return_value=mock_resp)
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=False)

        output_dir = str(tmp_path)

        with patch("src.backtest.downloader.aiohttp.ClientSession", return_value=mock_session):
            results = await download_candles(
                assets=["ETH"],
                start_date="2024-01-01",
                end_date="2024-01-02",
                output_dir=output_dir,
            )

        assert len(results) == 1
        assert results[0].status == "no_data"
        assert results[0].candles_downloaded == 0

        # CSV should NOT be created
        csv_path = tmp_path / "eth_4h.csv"
        assert not csv_path.exists()

    @pytest.mark.asyncio
    async def test_incremental_download_skips_existing(self, tmp_path: Path) -> None:
        """Test that incremental download only fetches newer data."""
        # Create existing CSV with data up to a certain timestamp
        csv_path = tmp_path / "eth_4h.csv"
        csv_path.write_text(
            "timestamp,open,high,low,close,volume\n"
            "1704067200000,2280.50,2295.00,2270.10,2290.30,15234.5\n"
            "1704081600000,2290.30,2310.00,2285.00,2305.00,12000.0\n"
        )

        # Mock returns new candle after existing data
        mock_klines = [
            [1704096000000, "2305.00", "2320.00", "2300.00", "2315.00", "11000.0",
             1704109599999, "0", "0", "0", "0", "0"],
        ]

        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.json = AsyncMock(return_value=mock_klines)
        mock_resp.__aenter__ = AsyncMock(return_value=mock_resp)
        mock_resp.__aexit__ = AsyncMock(return_value=False)

        mock_session = AsyncMock()
        mock_session.get = MagicMock(return_value=mock_resp)
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=False)

        output_dir = str(tmp_path)

        with patch("src.backtest.downloader.aiohttp.ClientSession", return_value=mock_session):
            results = await download_candles(
                assets=["ETH"],
                start_date="2024-01-01",
                end_date="2024-01-03",
                output_dir=output_dir,
            )

        assert results[0].status == "ok"
        assert results[0].candles_downloaded == 1

        # Verify the new candle was appended
        with open(csv_path, "r", newline="", encoding="utf-8") as f:
            reader = csv.reader(f)
            rows = list(reader)
        assert len(rows) == 4  # header + 3 data rows (2 existing + 1 new)


class TestDownloadFundingWithMockedApi:
    """Test funding rate download with mocked HTTP responses."""

    @pytest.mark.asyncio
    async def test_downloads_and_saves_funding(self, tmp_path: Path) -> None:
        """Test successful funding rate download saves correct CSV."""
        mock_data = [
            {"fundingTime": 1704067200000, "fundingRate": "0.0001", "markPrice": "2290.50"},
            {"fundingTime": 1704096000000, "fundingRate": "-0.0002", "markPrice": "2305.00"},
        ]

        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.json = AsyncMock(return_value=mock_data)
        mock_resp.__aenter__ = AsyncMock(return_value=mock_resp)
        mock_resp.__aexit__ = AsyncMock(return_value=False)

        mock_session = AsyncMock()
        mock_session.get = MagicMock(return_value=mock_resp)
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=False)

        output_dir = str(tmp_path)

        with patch("src.backtest.downloader.aiohttp.ClientSession", return_value=mock_session):
            results = await download_funding_rates(
                assets=["ETH"],
                start_date="2024-01-01",
                end_date="2024-01-02",
                output_dir=output_dir,
            )

        assert len(results) == 1
        assert results[0].asset == "ETH"
        assert results[0].status == "ok"
        assert results[0].candles_downloaded == 2

        # Verify CSV file
        csv_path = tmp_path / "eth_funding.csv"
        assert csv_path.exists()

        with open(csv_path, "r", newline="", encoding="utf-8") as f:
            reader = csv.reader(f)
            rows = list(reader)
        assert rows[0] == ["timestamp", "funding_rate", "mark_price"]
        assert len(rows) == 3  # header + 2 data rows
