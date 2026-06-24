"""Integration tests for the backtesting engine end-to-end flows.

Tests the full pipeline:
- Full backtest run with sample data files
- Download with mocked Binance API
- Sweep execution with small grid
- CSV export and re-import consistency

Requirements: 3.1, 5.1, 6.2
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.backtest.data_loader import load_candles, load_funding_rates
from src.backtest.data_models import (
    AlertEvent,
    CandleData,
    FundingData,
    PerformanceMetrics,
    SweepConfig,
)
from src.backtest.detector_metrics import compute_performance_metrics
from src.backtest.detector_runner import run_sliding_window
from src.backtest.reporter import export_alerts_csv, export_results_csv, format_summary_table
from src.backtest.sweep import run_parameter_sweep


# ── Fixtures ───────────────────────────────────────────────────────────────────


@pytest.fixture
def sample_candle_csv(tmp_path: Path) -> Path:
    """Write a sample candle CSV with 200 rows and return its path."""
    filepath = tmp_path / "eth_4h.csv"
    interval_ms = 14_400_000
    start_ts = 1_700_000_000_000  # arbitrary start

    rows = ["timestamp,open,high,low,close,volume"]
    price = 2000.0
    for i in range(200):
        delta = 5.0 * (1 if i % 4 < 2 else -1)
        o = price
        h = price + abs(delta) + 1.0
        l = price - abs(delta) - 1.0
        c = price + delta
        rows.append(f"{start_ts + i * interval_ms},{o:.2f},{h:.2f},{l:.2f},{c:.2f},1000.0")
        price = c

    filepath.write_text("\n".join(rows), encoding="utf-8")
    return filepath


@pytest.fixture
def sample_funding_csv(tmp_path: Path) -> Path:
    """Write a sample funding rate CSV and return its path."""
    filepath = tmp_path / "eth_funding.csv"
    interval_ms = 28_800_000  # 8h
    start_ts = 1_700_000_000_000

    rows = ["timestamp,funding_rate,mark_price"]
    for i in range(50):
        rate = 0.0001 if i % 3 != 0 else -0.0001
        rows.append(f"{start_ts + i * interval_ms},{rate:.6f},2000.00")

    filepath.write_text("\n".join(rows), encoding="utf-8")
    return filepath


@pytest.fixture
def sample_candles() -> list[CandleData]:
    """Return 200 CandleData objects."""
    interval_ms = 14_400_000
    start_ts = 1_700_000_000_000
    candles = []
    price = 2000.0
    for i in range(200):
        delta = 5.0 * (1 if i % 4 < 2 else -1)
        o = price
        h = price + abs(delta) + 1.0
        l = price - abs(delta) - 1.0
        c = price + delta
        candles.append(CandleData(
            timestamp=start_ts + i * interval_ms,
            open=o, high=h, low=l, close=c, volume=1000.0,
        ))
        price = c
    return candles


@pytest.fixture
def sample_funding() -> list[FundingData]:
    """Return 50 FundingData objects."""
    interval_ms = 28_800_000
    start_ts = 1_700_000_000_000
    return [
        FundingData(
            timestamp=start_ts + i * interval_ms,
            funding_rate=0.0001 if i % 3 != 0 else -0.0001,
            mark_price=2000.0,
        )
        for i in range(50)
    ]


# ── Full backtest pipeline ─────────────────────────────────────────────────────


class TestFullBacktestPipeline:
    """End-to-end: load CSV → run detector → compute metrics → format output."""

    def test_bottom_detector_full_pipeline(
        self, sample_candle_csv: Path, sample_funding_csv: Path
    ) -> None:
        """Full pipeline for bottom detector with real CSV files."""
        # 1. Load data
        candles = load_candles(str(sample_candle_csv))
        funding = load_funding_rates(str(sample_funding_csv))

        assert len(candles) == 200
        assert len(funding) == 50

        # 2. Run sliding window
        alerts = run_sliding_window(
            candles=candles,
            funding_rates=funding,
            detector_type="bottom",
            confluence_threshold=0.65,
            exit_threshold=0.30,
            weights={"volume": 1.0, "mtf_rsi": 1.0},
            warmup_bars=100,
        )
        assert isinstance(alerts, list)

        # 3. Compute metrics
        metrics = compute_performance_metrics(
            alerts=alerts,
            candles=candles,
            detector_type="bottom",
            lookforward_candles=6,
            accuracy_threshold_pct=2.0,
        )
        assert isinstance(metrics, PerformanceMetrics)
        assert metrics.total_alerts == len(alerts)

        # 4. Format output
        table = format_summary_table([("ETH", metrics)])
        assert isinstance(table, str)
        assert len(table) > 0

    def test_top_detector_full_pipeline(self, sample_candle_csv: Path) -> None:
        """Full pipeline for top detector without funding data."""
        candles = load_candles(str(sample_candle_csv))

        alerts = run_sliding_window(
            candles=candles,
            funding_rates=None,
            detector_type="top",
            confluence_threshold=0.65,
            exit_threshold=0.30,
            weights={"rsi_overbought": 1.0, "ema_overextension": 1.0},
            warmup_bars=60,
        )

        metrics = compute_performance_metrics(
            alerts=alerts,
            candles=candles,
            detector_type="top",
            lookforward_candles=6,
            accuracy_threshold_pct=2.0,
        )

        assert metrics.total_alerts == len(alerts)
        if metrics.accuracy_rate is not None:
            assert 0.0 <= metrics.accuracy_rate <= 100.0

    def test_pipeline_with_missing_funding_file(
        self, sample_candle_csv: Path
    ) -> None:
        """Pipeline proceeds gracefully when funding file is absent."""
        candles = load_candles(str(sample_candle_csv))

        # No funding data — should not raise
        alerts = run_sliding_window(
            candles=candles,
            funding_rates=None,
            detector_type="bottom",
            confluence_threshold=0.65,
            exit_threshold=0.30,
            weights={"volume": 1.0},
            warmup_bars=100,
        )
        assert isinstance(alerts, list)

    def test_per_asset_error_isolation(
        self, sample_candle_csv: Path, tmp_path: Path
    ) -> None:
        """One asset failing (missing file) doesn't prevent others from running."""
        candles_eth = load_candles(str(sample_candle_csv))

        results = []
        failed = []

        for asset in ["ETH", "BTC"]:  # BTC has no file
            try:
                if asset == "ETH":
                    candles = candles_eth
                else:
                    candles = load_candles(str(tmp_path / "btc_4h.csv"))  # missing

                alerts = run_sliding_window(
                    candles=candles,
                    funding_rates=None,
                    detector_type="bottom",
                    confluence_threshold=0.65,
                    exit_threshold=0.30,
                    weights={"volume": 1.0},
                    warmup_bars=100,
                )
                metrics = compute_performance_metrics(
                    alerts=alerts,
                    candles=candles,
                    detector_type="bottom",
                    lookforward_candles=6,
                    accuracy_threshold_pct=2.0,
                )
                results.append((asset, metrics))
            except FileNotFoundError:
                failed.append(asset)

        assert "ETH" in [r[0] for r in results]
        assert "BTC" in failed


# ── CSV export and re-import consistency ──────────────────────────────────────


class TestCSVExportReimport:
    """Requirement 6.2: CSV export and re-import consistency."""

    def test_results_csv_roundtrip(
        self, tmp_path: Path, sample_candles: list[CandleData]
    ) -> None:
        """Export results to CSV and re-import — values should match."""
        alerts = run_sliding_window(
            candles=sample_candles,
            funding_rates=None,
            detector_type="bottom",
            confluence_threshold=0.65,
            exit_threshold=0.30,
            weights={"volume": 1.0, "mtf_rsi": 1.0},
            warmup_bars=100,
        )
        metrics = compute_performance_metrics(
            alerts=alerts,
            candles=sample_candles,
            detector_type="bottom",
            lookforward_candles=6,
            accuracy_threshold_pct=2.0,
        )

        output_path = str(tmp_path / "results.csv")
        export_results_csv([("ETH", metrics)], output_path)

        # Re-import
        with open(output_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            rows = list(reader)

        assert len(rows) == 1
        row = rows[0]
        assert row["asset"] == "ETH"
        assert int(row["total_alerts"]) == metrics.total_alerts

    def test_results_csv_headers_only_when_empty(self, tmp_path: Path) -> None:
        """Empty results → CSV with headers only, no data rows."""
        output_path = str(tmp_path / "empty_results.csv")
        export_results_csv([], output_path)

        with open(output_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            rows = list(reader)

        assert rows == []
        # File should exist and have headers
        content = Path(output_path).read_text()
        assert "asset" in content
        assert "total_alerts" in content

    def test_alerts_csv_roundtrip(self, tmp_path: Path) -> None:
        """Export alerts to CSV and verify structure."""
        alerts = [
            AlertEvent(
                timestamp=1_700_000_000_000,
                asset="ETH",
                direction="bottom",
                confluence_score=0.75,
                signal_strengths={"volume": 0.8, "mtf_rsi": 0.7},
                entry_price=2000.0,
                exit_timestamp=1_700_014_400_000,
                exit_price=2050.0,
            ),
            AlertEvent(
                timestamp=1_700_028_800_000,
                asset="ETH",
                direction="bottom",
                confluence_score=0.68,
                signal_strengths={"volume": 0.6},
                entry_price=2050.0,
            ),
        ]

        output_path = str(tmp_path / "alerts.csv")
        export_alerts_csv(alerts, output_path)

        with open(output_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            rows = list(reader)

        assert len(rows) == 2
        assert rows[0]["asset"] == "ETH"
        assert rows[0]["direction"] == "bottom"
        assert float(rows[0]["entry_price"]) == pytest.approx(2000.0)
        assert rows[1]["exit_timestamp"] == ""  # no exit

    def test_alerts_csv_headers_only_when_empty(self, tmp_path: Path) -> None:
        """Empty alerts → CSV with headers only."""
        output_path = str(tmp_path / "empty_alerts.csv")
        export_alerts_csv([], output_path)

        with open(output_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            rows = list(reader)

        assert rows == []

    def test_csv_creates_parent_directories(self, tmp_path: Path) -> None:
        """CSV export creates nested directories if they don't exist."""
        output_path = str(tmp_path / "nested" / "deep" / "results.csv")
        export_results_csv([], output_path)
        assert Path(output_path).exists()


# ── Sweep with small grid ──────────────────────────────────────────────────────


class TestSweepIntegration:
    """Requirement 5.1: sweep execution with small grid."""

    def test_small_sweep_completes(self, sample_candles: list[CandleData]) -> None:
        """Small sweep grid completes and returns ranked results."""
        config = SweepConfig(
            threshold_range=(0.6, 0.7, 0.1),  # 2 values
            exit_threshold_range=(0.2, 0.3, 0.1),  # 2 values
            weight_range=(1.0, 2.0, 1.0),  # 2 values per signal
            max_combinations=50_000,
            workers=1,
            top_n=5,
            optimization_target="accuracy_rate",
        )
        results = run_parameter_sweep(
            candles=sample_candles,
            funding_rates=None,
            detector_type="bottom",
            sweep_config=config,
            lookforward_candles=6,
            accuracy_threshold_pct=2.0,
        )
        assert isinstance(results, list)
        assert len(results) >= 1
        # Ranks should be sequential starting from 1
        for i, r in enumerate(results, start=1):
            assert r.rank == i

    def test_sweep_results_have_valid_metrics(
        self, sample_candles: list[CandleData]
    ) -> None:
        """All sweep results have valid PerformanceMetrics."""
        config = SweepConfig(
            threshold_range=(0.7, 0.7, 0.1),
            exit_threshold_range=(0.3, 0.3, 0.1),
            weight_range=(1.0, 1.0, 1.0),
            workers=1,
            top_n=10,
        )
        results = run_parameter_sweep(
            candles=sample_candles,
            funding_rates=None,
            detector_type="bottom",
            sweep_config=config,
            lookforward_candles=6,
            accuracy_threshold_pct=2.0,
        )
        for r in results:
            assert isinstance(r.metrics, PerformanceMetrics)
            assert r.metrics.total_alerts >= 0
            if r.metrics.accuracy_rate is not None:
                assert 0.0 <= r.metrics.accuracy_rate <= 100.0

    def test_sweep_determinism_integration(
        self, sample_candles: list[CandleData]
    ) -> None:
        """Running sweep twice produces identical results."""
        config = SweepConfig(
            threshold_range=(0.6, 0.7, 0.1),
            exit_threshold_range=(0.2, 0.3, 0.1),
            weight_range=(1.0, 1.0, 1.0),
            workers=1,
            top_n=5,
        )
        results1 = run_parameter_sweep(
            candles=sample_candles,
            funding_rates=None,
            detector_type="bottom",
            sweep_config=config,
            lookforward_candles=6,
            accuracy_threshold_pct=2.0,
        )
        results2 = run_parameter_sweep(
            candles=sample_candles,
            funding_rates=None,
            detector_type="bottom",
            sweep_config=config,
            lookforward_candles=6,
            accuracy_threshold_pct=2.0,
        )
        assert len(results1) == len(results2)
        for r1, r2 in zip(results1, results2):
            assert r1.params == r2.params
            assert r1.rank == r2.rank


# ── Download with mocked Binance API ──────────────────────────────────────────


class TestDownloadMockedAPI:
    """Test download with mocked Binance API responses."""

    @pytest.mark.asyncio
    async def test_download_candles_mocked(self, tmp_path: Path) -> None:
        """Download candles with mocked Binance API returns DownloadResult."""
        from src.backtest.downloader import download_candles

        # Mock Binance klines response: list of [ts, open, high, low, close, vol, ...]
        mock_klines = []
        for i in range(5):
            ts = 1_700_000_000_000 + i * 14_400_000
            mock_klines.append([
                ts, "2000.00", "2010.00", "1990.00", "2005.00",
                "1000.0", ts + 14_399_999, "2005000.0", 100, "500.0", "1002500.0", "0"
            ])

        # Build async context manager mock for aiohttp.ClientSession
        mock_json_candles = AsyncMock(return_value=mock_klines)
        mock_json_empty = AsyncMock(return_value=[])

        mock_resp_candles = MagicMock()
        mock_resp_candles.status = 200
        mock_resp_candles.json = mock_json_candles
        mock_resp_candles.__aenter__ = AsyncMock(return_value=mock_resp_candles)
        mock_resp_candles.__aexit__ = AsyncMock(return_value=False)

        mock_resp_empty = MagicMock()
        mock_resp_empty.status = 200
        mock_resp_empty.json = mock_json_empty
        mock_resp_empty.__aenter__ = AsyncMock(return_value=mock_resp_empty)
        mock_resp_empty.__aexit__ = AsyncMock(return_value=False)

        mock_session = MagicMock()
        mock_session.get = MagicMock(side_effect=[mock_resp_candles, mock_resp_empty])
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=False)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            results = await download_candles(
                assets=["ETH"],
                start_date="2023-11-14",
                end_date="2023-11-15",
                concurrency=1,
                output_dir=str(tmp_path),
            )

        assert len(results) == 1
        result = results[0]
        assert result.asset == "ETH"
        assert result.status in ("ok", "no_data", "error")

    @pytest.mark.asyncio
    async def test_download_funding_rates_mocked(self, tmp_path: Path) -> None:
        """Download funding rates with mocked Binance API."""
        from src.backtest.downloader import download_funding_rates

        mock_funding = [
            {
                "symbol": "ETHUSDT",
                "fundingTime": 1_700_000_000_000 + i * 28_800_000,
                "fundingRate": "0.0001",
                "markPrice": "2000.00",
            }
            for i in range(3)
        ]

        mock_json_funding = AsyncMock(return_value=mock_funding)
        mock_json_empty = AsyncMock(return_value=[])

        mock_resp_funding = MagicMock()
        mock_resp_funding.status = 200
        mock_resp_funding.json = mock_json_funding
        mock_resp_funding.__aenter__ = AsyncMock(return_value=mock_resp_funding)
        mock_resp_funding.__aexit__ = AsyncMock(return_value=False)

        mock_resp_empty = MagicMock()
        mock_resp_empty.status = 200
        mock_resp_empty.json = mock_json_empty
        mock_resp_empty.__aenter__ = AsyncMock(return_value=mock_resp_empty)
        mock_resp_empty.__aexit__ = AsyncMock(return_value=False)

        mock_session = MagicMock()
        mock_session.get = MagicMock(side_effect=[mock_resp_funding, mock_resp_empty])
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=False)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            results = await download_funding_rates(
                assets=["ETH"],
                start_date="2023-11-14",
                end_date="2023-11-15",
                concurrency=1,
                output_dir=str(tmp_path),
            )

        assert len(results) == 1
        assert results[0].asset == "ETH"
        assert results[0].status in ("ok", "no_data", "error")

    @pytest.mark.asyncio
    async def test_download_handles_api_error_gracefully(
        self, tmp_path: Path
    ) -> None:
        """API error for one asset returns error status, not exception."""
        from src.backtest.downloader import download_candles
        import aiohttp

        mock_session = MagicMock()
        mock_session.get = MagicMock(side_effect=aiohttp.ClientConnectorError(
            connection_key=MagicMock(), os_error=OSError("Connection refused")
        ))
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=False)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            results = await download_candles(
                assets=["ETH"],
                start_date="2023-11-14",
                end_date="2023-11-15",
                concurrency=1,
                output_dir=str(tmp_path),
            )

        assert len(results) == 1
        assert results[0].status == "error"
        assert results[0].asset == "ETH"


# ── CLI integration ────────────────────────────────────────────────────────────


class TestCLIIntegration:
    """Test CLI argument parsing and subcommand dispatch."""

    def test_no_subcommand_returns_nonzero(self) -> None:
        from src.backtest_cli_v2 import main
        exit_code = main([])
        assert exit_code != 0

    def test_download_start_after_end_returns_error(self) -> None:
        from src.backtest_cli_v2 import main
        import asyncio

        exit_code = main([
            "download",
            "--start-date", "2024-06-01",
            "--end-date", "2024-01-01",
        ])
        assert exit_code == 1

    def test_invalid_date_format_raises_system_exit(self) -> None:
        from src.backtest_cli_v2 import main
        with pytest.raises(SystemExit):
            main(["download", "--start-date", "not-a-date"])

    def test_run_missing_detector_raises_system_exit(self) -> None:
        from src.backtest_cli_v2 import main
        with pytest.raises(SystemExit):
            main(["run"])  # --detector is required

    def test_sweep_missing_detector_raises_system_exit(self) -> None:
        from src.backtest_cli_v2 import main
        with pytest.raises(SystemExit):
            main(["sweep"])  # --detector is required

    def test_report_missing_dir_returns_error(self, tmp_path: Path) -> None:
        from src.backtest_cli_v2 import main
        nonexistent = str(tmp_path / "nonexistent_dir")
        exit_code = main(["report", "--results-dir", nonexistent])
        assert exit_code == 1

    def test_report_empty_dir_returns_zero(self, tmp_path: Path) -> None:
        from src.backtest_cli_v2 import main
        exit_code = main(["report", "--results-dir", str(tmp_path)])
        assert exit_code == 0
