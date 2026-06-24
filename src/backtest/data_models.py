"""Core data models for the detector backtesting engine.

Dataclasses yang digunakan oleh semua komponen backtesting engine:
- CandleData & FundingData: input data dari CSV
- AlertEvent: output dari sliding window runner
- PerformanceMetrics: hasil perhitungan metrik performa
- BacktestRunResult: hasil lengkap satu backtest run
- SweepConfig & SweepResult: konfigurasi dan hasil parameter sweep
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class CandleData:
    """Historical 4H OHLCV candle data loaded from CSV.

    Represents a single candlestick with timestamp in Unix milliseconds.
    """

    timestamp: int  # Unix milliseconds
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass
class FundingData:
    """Historical funding rate data loaded from CSV.

    Represents a single funding rate entry from Binance Futures.
    """

    timestamp: int  # Unix milliseconds
    funding_rate: float
    mark_price: float


@dataclass
class AlertEvent:
    """Record of a detector alert trigger and optional exit.

    Created when confluence score crosses above the entry threshold.
    Completed when score drops below exit threshold.
    """

    timestamp: int
    asset: str
    direction: str  # "top" or "bottom"
    confluence_score: float
    signal_strengths: dict[str, float]
    entry_price: float
    exit_timestamp: int | None = None
    exit_price: float | None = None


@dataclass
class PerformanceMetrics:
    """Performance metrics computed from backtest alert events.

    All rate/return fields are None when total_alerts is 0.
    """

    total_alerts: int
    accuracy_rate: float | None  # percentage
    false_positive_rate: float | None  # percentage
    average_return: float | None  # percentage
    median_return: float | None  # percentage
    max_drawdown: float | None  # percentage
    average_duration_candles: float | None
    excluded_alerts: int = 0


@dataclass
class BacktestRunResult:
    """Complete result of a single backtest run for one asset."""

    asset: str
    detector_type: str  # "top" or "bottom"
    alerts: list[AlertEvent]
    total_candles_processed: int
    config_used: dict


@dataclass
class SweepConfig:
    """Configuration for parameter sweep optimization.

    Ranges are defined as (start, end, step) tuples.
    """

    threshold_range: tuple[float, float, float]  # start, end, step
    exit_threshold_range: tuple[float, float, float] | None = None
    weight_range: tuple[float, float, float] = (0.0, 5.0, 1.0)
    max_combinations: int = 50_000
    workers: int = -1  # -1 = CPU count - 1
    top_n: int = 10
    optimization_target: str = "accuracy_rate"


@dataclass
class SweepResult:
    """Result of a single parameter combination in a sweep."""

    params: dict[str, float]
    metrics: PerformanceMetrics
    asset: str
    rank: int


@dataclass
class DownloadResult:
    """Result of downloading historical data for a single asset.

    Attributes
    ----------
    asset : str
        The asset symbol (e.g., "ETH", "BTC").
    candles_downloaded : int
        Number of new candles/entries downloaded in this run.
    date_range : tuple[str, str]
        ISO date strings (start, end) of the downloaded data range.
    status : str
        One of "ok", "no_data", or "error".
    message : str
        Optional descriptive message (e.g., error details or warning).
    """

    asset: str
    candles_downloaded: int
    date_range: tuple[str, str]
    status: str  # "ok", "no_data", "error"
    message: str = ""
