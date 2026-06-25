# Design Document: Backtesting Engine

## Overview

Backtesting Engine adalah komponen yang mengevaluasi performa Top Detector dan Bottom Detector terhadap data historis. Engine ini mendownload historical candle dan funding rate data dari Binance, menjalankan detector yang sudah ada (pure function analyzers) secara sliding window pada data historis, mencatat alert events, menghitung performance metrics, dan mendukung parameter sweep untuk optimasi konfigurasi.

### Design Decisions

1. **Direct reuse of existing analyzers** — Semua signal computation dilakukan melalui existing pure functions di `src/top_detector/` dan `src/bottom_detector/`. Tidak ada duplikasi logika. Ini menjamin konsistensi antara live detection dan backtesting.

2. **Separation of concerns** — Engine dibagi menjadi modul-modul independen: downloader (I/O), runner (orchestration), metrics (pure computation), sweep (parallelism), dan CLI (interface). Setiap modul bisa ditest secara terpisah.

3. **Pure function metrics** — Performance metrics calculation adalah pure function tanpa I/O, memudahkan property-based testing dan memastikan deterministic output.

4. **Multiprocessing for sweep** — Parameter sweep menggunakan `multiprocessing` (bukan asyncio) karena CPU-bound computation. Asyncio digunakan hanya untuk concurrent downloads (I/O-bound).

5. **Incremental download** — Data download mendukung incremental mode untuk menghindari re-download data yang sudah ada, menghemat waktu dan API quota.

## Architecture

```mermaid
graph TD
    CLI[CLI Interface<br/>src/backtest_cli_v2.py] --> DL[Historical Data Downloader<br/>src/backtest/downloader.py]
    CLI --> RUN[Sliding Window Runner<br/>src/backtest/detector_runner.py]
    CLI --> SW[Parameter Sweep<br/>src/backtest/sweep.py]
    CLI --> RPT[Reporter<br/>src/backtest/reporter.py]

    DL -->|CSV files| DATA[(data/backtest/*.csv)]
    DATA --> RUN
    RUN -->|Alert Events| METRICS[Performance Metrics<br/>src/backtest/detector_metrics.py]
    METRICS --> RPT

    RUN --> TD[Top Detector Analyzers<br/>src/top_detector/analyzers/]
    RUN --> BD[Bottom Detector Analyzers<br/>src/bottom_detector/analyzers/]
    RUN --> TS[Top Scorer<br/>src/top_detector/scorer.py]
    RUN --> BS[Bottom Scorer<br/>src/bottom_detector/scorer.py]

    SW -->|multiprocessing| RUN
    SW --> METRICS

    CFG[BacktestSettings<br/>src/backtest/config.py] --> CLI
    CFG --> RUN
    CFG --> SW
```

### Data Flow

```mermaid
sequenceDiagram
    participant User
    participant CLI
    participant Downloader
    participant Runner
    participant Analyzers
    participant Scorer
    participant Metrics
    participant Reporter

    User->>CLI: backtest download --start-date 2024-01-01
    CLI->>Downloader: fetch_candles(assets, date_range)
    Downloader->>Downloader: async download with pagination
    Downloader-->>CLI: CSV files saved

    User->>CLI: backtest run --detector top --assets ETH
    CLI->>Runner: run_backtest(config)
    Runner->>Runner: load CSV data + validate
    loop For each candle step
        Runner->>Analyzers: analyze(candle_window)
        Analyzers-->>Runner: SignalResult[]
        Runner->>Scorer: compute_confluence(signals, weights)
        Scorer-->>Runner: ConfluenceResult
        Runner->>Runner: check threshold crossing → AlertEvent
    end
    Runner-->>CLI: list[AlertEvent]
    CLI->>Metrics: compute_metrics(alerts, price_data)
    Metrics-->>CLI: PerformanceMetrics
    CLI->>Reporter: format_output(metrics)
    Reporter-->>User: table/CSV output
```

## Components and Interfaces

### 1. BacktestSettings (`src/backtest/backtest_config.py`)

Configuration management menggunakan pydantic-settings, konsisten dengan TopDetectorSettings dan BottomDetectorSettings.

```python
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, model_validator

class BacktestSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="BACKTEST_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Core parameters
    lookforward_hours: int = Field(default=24, ge=4, le=120)
    accuracy_threshold_pct: float = Field(default=2.0, gt=0.0, le=20.0)
    max_concurrent_downloads: int = Field(default=3, ge=1, le=10)
    sweep_workers: int = Field(default=-1)  # -1 = CPU count - 1

    # Derived
    @property
    def lookforward_candles(self) -> int:
        return self.lookforward_hours // 4
```

### 2. Historical Data Downloader (`src/backtest/downloader.py`)

Async module untuk mendownload candle dan funding rate data dari Binance API.

```python
@dataclass
class DownloadResult:
    asset: str
    candles_downloaded: int
    date_range: tuple[str, str]
    status: str  # "ok", "no_data", "error"

async def download_candles(
    assets: list[str],
    start_date: str,
    end_date: str,
    concurrency: int = 3,
    output_dir: str = "data/backtest",
) -> list[DownloadResult]: ...

async def download_funding_rates(
    assets: list[str],
    start_date: str,
    end_date: str,
    concurrency: int = 3,
    output_dir: str = "data/backtest",
) -> list[DownloadResult]: ...
```

### 3. Data Loader & Validator (`src/backtest/data_loader.py`)

Loads and validates CSV data before backtesting.

```python
@dataclass
class CandleData:
    timestamp: int      # Unix ms
    open: float
    high: float
    low: float
    close: float
    volume: float

@dataclass
class FundingData:
    timestamp: int
    funding_rate: float
    mark_price: float

def load_candles(filepath: str) -> list[CandleData]:
    """Load and validate candle CSV. Raises ValidationError on invalid data."""
    ...

def load_funding_rates(filepath: str) -> list[FundingData]:
    """Load and validate funding rate CSV. Raises ValidationError on invalid data."""
    ...

def validate_candles(candles: list[CandleData]) -> list[str]:
    """Pure function: returns list of validation warnings (gaps, etc.)."""
    ...
```

### 4. Sliding Window Runner (`src/backtest/detector_runner.py`)

Core backtest execution engine.

```python
@dataclass
class AlertEvent:
    timestamp: int
    asset: str
    direction: str          # "top" or "bottom"
    confluence_score: float
    signal_strengths: dict[str, float]
    entry_price: float
    exit_timestamp: int | None = None
    exit_price: float | None = None

@dataclass
class BacktestRunResult:
    asset: str
    detector_type: str
    alerts: list[AlertEvent]
    total_candles_processed: int
    config_used: dict

def run_sliding_window(
    candles: list[CandleData],
    funding_rates: list[FundingData] | None,
    detector_type: str,  # "top" or "bottom"
    confluence_threshold: float,
    exit_threshold: float,
    weights: dict[str, float],
    warmup_bars: int,
) -> list[AlertEvent]:
    """Pure function: run detector over candle data, return alert events.
    
    Deterministic — same inputs always produce same outputs.
    """
    ...
```

### 5. Performance Metrics (`src/backtest/detector_metrics.py`)

Pure function module for computing performance metrics from alert events.

```python
@dataclass
class PerformanceMetrics:
    total_alerts: int
    accuracy_rate: float | None       # percentage
    false_positive_rate: float | None  # percentage
    average_return: float | None       # percentage
    median_return: float | None        # percentage
    max_drawdown: float | None         # percentage
    average_duration_candles: float | None
    excluded_alerts: int               # alerts too close to end of data

def compute_performance_metrics(
    alerts: list[AlertEvent],
    candles: list[CandleData],
    detector_type: str,
    lookforward_candles: int,
    accuracy_threshold_pct: float,
) -> PerformanceMetrics:
    """Pure function: compute all metrics from alerts and price data.
    
    No I/O. Deterministic.
    """
    ...
```

### 6. Parameter Sweep (`src/backtest/sweep.py`)

Parallel parameter optimization using multiprocessing.

```python
@dataclass
class SweepConfig:
    threshold_range: tuple[float, float, float]  # start, end, step
    exit_threshold_range: tuple[float, float, float] | None
    weight_range: tuple[float, float, float]
    max_combinations: int = 50_000
    workers: int = -1  # -1 = CPU count - 1
    top_n: int = 10
    optimization_target: str = "accuracy_rate"

@dataclass
class SweepResult:
    params: dict[str, float]
    metrics: PerformanceMetrics
    rank: int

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
    """
    ...
```

### 7. Reporter (`src/backtest/reporter.py`)

Output formatting and CSV export.

```python
def format_summary_table(
    results: list[tuple[str, PerformanceMetrics]],
) -> str:
    """Format results as ASCII table for terminal display."""
    ...

def export_results_csv(
    results: list[tuple[str, PerformanceMetrics]],
    output_path: str,
) -> None: ...

def export_alerts_csv(
    alerts: list[AlertEvent],
    output_path: str,
) -> None: ...
```

### 8. CLI Interface (`src/backtest_cli_v2.py`)

Entry point with subcommands using argparse (consistent with existing `src/backtest_cli.py`).

```python
# Subcommands:
#   download  - fetch historical data from Binance
#   run       - execute backtest with sliding window
#   sweep     - parameter optimization
#   report    - generate summary from saved results
```

## Data Models

### CSV File Formats

**Candle CSV** (`data/backtest/{symbol_lower}_4h.csv`):
```
timestamp,open,high,low,close,volume
1704067200000,2280.50,2295.00,2270.10,2290.30,15234.5
```

**Funding Rate CSV** (`data/backtest/{symbol_lower}_funding.csv`):
```
timestamp,funding_rate,mark_price
1704067200000,0.0001,2290.50
```

**Results CSV** (`data/backtest/results_{timestamp}.csv`):
```
asset,total_alerts,accuracy_rate,false_positive_rate,average_return,median_return,max_drawdown,avg_duration
ETH,15,73.33,13.33,3.45,2.80,5.20,8.5
```

**Alerts CSV** (`data/backtest/alerts_{timestamp}.csv`):
```
timestamp,asset,direction,confluence_score,signal_strengths,entry_price,exit_price,return_pct,lookforward_return_pct
```

### Core Data Structures

```python
# Input data (loaded from CSV)
@dataclass
class CandleData:
    timestamp: int      # Unix milliseconds
    open: float
    high: float
    low: float
    close: float
    volume: float

@dataclass
class FundingData:
    timestamp: int      # Unix milliseconds
    funding_rate: float
    mark_price: float

# Backtest output
@dataclass
class AlertEvent:
    timestamp: int
    asset: str
    direction: str          # "top" | "bottom"
    confluence_score: float
    signal_strengths: dict[str, float]
    entry_price: float
    exit_timestamp: int | None = None
    exit_price: float | None = None

@dataclass
class PerformanceMetrics:
    total_alerts: int
    accuracy_rate: float | None
    false_positive_rate: float | None
    average_return: float | None
    median_return: float | None
    max_drawdown: float | None
    average_duration_candles: float | None
    excluded_alerts: int = 0

# Sweep output
@dataclass
class SweepResult:
    params: dict[str, float]
    metrics: PerformanceMetrics
    asset: str
    rank: int
```

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: Candle data validation correctness

*For any* candle dataset, the validation function SHALL accept the data if and only if: timestamps are monotonically increasing with no duplicates, all OHLCV values are positive, and the OHLCV constraint (low ≤ open ≤ high, low ≤ close ≤ high, volume ≥ 0) holds for every candle.

**Validates: Requirements 8.1, 8.3**

### Property 2: Funding rate validation correctness

*For any* funding rate dataset, the validation function SHALL accept the data if and only if: timestamps are monotonically increasing and all funding_rate values are within bounds (-0.1 to 0.1).

**Validates: Requirements 8.5**

### Property 3: Sliding window determinism

*For any* valid candle dataset, funding rate dataset, and detector configuration, running the sliding window runner twice with identical inputs SHALL produce identical lists of AlertEvents.

**Validates: Requirements 3.8**

### Property 4: Alert threshold crossing detection

*For any* sequence of confluence scores produced by the sliding window runner, an AlertEvent SHALL be recorded if and only if the score crosses above the confluence_threshold from a previous score at or below the threshold, and the alert SHALL be closed when the score drops below the exit_threshold.

**Validates: Requirements 3.5, 3.6**

### Property 5: Warmup period respected

*For any* valid candle dataset and detector configuration, no AlertEvent SHALL have a timestamp corresponding to a candle index less than the required warmup bars (60 for Top Detector, 100 for Bottom Detector).

**Validates: Requirements 3.3**

### Property 6: Metrics accuracy and false positive rate correctness

*For any* set of AlertEvents with known price data and a given lookforward window, the computed accuracy_rate SHALL equal the percentage of non-excluded alerts where price moved in the predicted direction by at least accuracy_threshold, and false_positive_rate SHALL equal the percentage where price moved against prediction by more than accuracy_threshold.

**Validates: Requirements 4.2, 4.3, 4.7**

### Property 7: Average return computation correctness

*For any* set of AlertEvents with known price data, the computed average_return SHALL equal the arithmetic mean of ((end_price - trigger_price) / trigger_price) * 100 for Bottom Detector and ((trigger_price - end_price) / trigger_price) * 100 for Top Detector, computed over all non-excluded alerts.

**Validates: Requirements 4.4**

### Property 8: Max drawdown computation correctness

*For any* AlertEvent with price data in the lookforward window, the computed max_drawdown SHALL equal the maximum adverse price movement (highest rise from trigger for Top Detector, largest drop from trigger for Bottom Detector) expressed as a percentage.

**Validates: Requirements 4.5**

### Property 9: Lookforward exclusion rule

*For any* set of AlertEvents, alerts that have fewer than lookforward_candles remaining in the dataset after their trigger timestamp SHALL be excluded from accuracy, return, and drawdown metric calculations.

**Validates: Requirements 4.9**

### Property 10: Backtest-live score equivalence

*For any* valid candle window and detector configuration, the confluence score produced by the backtest runner SHALL be identical to the score produced by directly invoking the live detector's scorer with the same data and weights.

**Validates: Requirements 9.4**

### Property 11: Parameter sweep combination validation

*For any* parameter combination in a sweep grid, the combination SHALL be accepted if and only if: exit_threshold < confluence_threshold, all weights ≥ 0, and at least one weight > 0. The count of skipped combinations SHALL equal the number of invalid combinations in the grid.

**Validates: Requirements 5.4, 5.5**

### Property 12: Sweep ranking correctness

*For any* set of sweep results, the top-N output SHALL be sorted by the optimization target (descending for accuracy_rate/average_return/median_return, ascending for false_positive_rate), with ties broken by lowest max_drawdown, then alphabetical asset symbol.

**Validates: Requirements 5.7**

### Property 13: Sweep determinism

*For any* valid sweep grid and historical dataset, running the parameter sweep twice SHALL produce identical rankings.

**Validates: Requirements 5.11**

### Property 14: Invalid date rejection

*For any* pair of dates where start_date > end_date, or where either date is not a valid ISO 8601 date string, the download command SHALL reject the input with a non-zero exit code.

**Validates: Requirements 1.3**

### Property 15: CSV platform independence

*For any* valid CSV content, parsing SHALL produce identical in-memory representation regardless of whether the file uses CRLF or LF line endings.

**Validates: Requirements 8.6**

### Property 16: Number formatting consistency

*For any* valid numeric value, the formatter SHALL produce: exactly 2 decimal places for percentages, exactly 3 decimal places for confluence scores, and exactly 2 decimal places for prices.

**Validates: Requirements 6.4**

### Property 17: Runner proceeds without funding data

*For any* valid candle dataset without funding rate data, the sliding window runner SHALL complete execution and produce valid AlertEvents (possibly different from a run with funding data, but structurally valid).

**Validates: Requirements 3.10**

### Property 18: Invalid configuration rejection

*For any* configuration with negative lookforward_hours or accuracy_threshold_pct ≤ 0, the BacktestSettings SHALL reject the configuration with a validation error.

**Validates: Requirements 10.5**

## Error Handling

### Error Categories

| Category | Example | Handling |
|----------|---------|----------|
| **Network errors** | Binance API timeout, rate limit | Retry with exponential backoff (max 3), then log error and continue to next asset |
| **Data validation errors** | Non-monotonic timestamps, negative prices | Reject dataset, exit with descriptive error message |
| **File I/O errors** | Missing CSV, permission denied | Log error, skip asset, continue with remaining assets |
| **Configuration errors** | Invalid threshold, negative lookforward | Exit immediately with non-zero code and error message |
| **Sweep errors** | All combinations invalid, > 50k combinations | Exit with non-zero code and descriptive message |

### Error Propagation Strategy

1. **Download phase**: Errors are per-asset. One asset failing doesn't stop others. Summary logged at end.
2. **Validation phase**: Fatal — invalid data stops the backtest for that asset entirely.
3. **Execution phase**: Per-asset isolation. One asset failing doesn't affect others.
4. **Metrics phase**: Pure function — no errors possible if inputs are valid (guaranteed by validation phase).
5. **Sweep phase**: Invalid combinations are silently skipped. Only fatal if ALL combinations are invalid.

### Logging Strategy

- `ERROR`: Fatal conditions that prevent operation (invalid data, missing required files)
- `WARNING`: Non-fatal issues (data gaps, missing funding rates, skipped assets)
- `INFO`: Normal operation progress (download counts, backtest completion)
- `DEBUG`: Detailed execution info (per-candle scores, individual signal results)

## Testing Strategy

### Property-Based Testing (Hypothesis)

The backtesting engine is well-suited for property-based testing because:
- Core computation (metrics, validation, scoring) is implemented as pure functions
- The sliding window runner is deterministic
- Input spaces are large (arbitrary candle sequences, parameter combinations)

**Library**: [Hypothesis](https://hypothesis.readthedocs.io/) (already used in the project — `.hypothesis/` directory exists)

**Configuration**: Minimum 100 iterations per property test.

**Tag format**: `# Feature: backtesting-engine, Property {N}: {property_text}`

Each correctness property (1–18) maps to a single property-based test. Key generators needed:

- `candle_data()` — generates valid CandleData sequences with monotonic timestamps and valid OHLCV constraints
- `invalid_candle_data()` — generates CandleData with specific violations
- `funding_data()` — generates valid FundingData sequences
- `alert_events()` — generates AlertEvent lists with valid structure
- `detector_config()` — generates valid threshold/weight combinations
- `sweep_grid()` — generates SweepConfig with various parameter ranges

### Unit Tests (pytest)

Focus on:
- CLI argument parsing (all subcommands, missing params, invalid values)
- CSV file format (correct columns, encoding)
- Incremental download logic
- Report formatting
- Edge cases (zero alerts, empty datasets, single candle)

### Integration Tests

Focus on:
- End-to-end download with mocked Binance API
- Full backtest run with sample data files
- Sweep execution with small grid
- CSV export and re-import consistency

### Test Organization

```
tests/
├── test_backtest_config.py          # Configuration validation
├── test_backtest_data_loader.py     # CSV loading and validation (Properties 1, 2, 15)
├── test_backtest_detector_runner.py # Sliding window logic (Properties 3, 4, 5, 10, 17)
├── test_backtest_metrics.py         # Performance metrics (Properties 6, 7, 8, 9)
├── test_backtest_sweep.py           # Parameter sweep (Properties 11, 12, 13)
├── test_backtest_downloader.py      # Download with mocked API (Property 14)
├── test_backtest_reporter.py        # Output formatting (Property 16)
├── test_backtest_cli.py             # CLI parsing
└── test_backtest_integration.py     # End-to-end flows
```

