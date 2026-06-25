# Implementation Plan: Backtesting Engine

## Overview

Implement a backtesting engine that evaluates Top Detector and Bottom Detector performance against historical data. The engine downloads historical candle and funding rate data from Binance, runs existing pure function analyzers via sliding window, computes performance metrics, and supports parameter sweep for configuration optimization. All implementation in Python, reusing existing analyzer modules directly.

## Tasks

- [x] 1. Set up backtest module structure and configuration
  - [x] 1.1 Create BacktestSettings configuration class
    - Create `src/backtest/backtest_config.py` with pydantic-settings BaseSettings class
    - Define fields: lookforward_hours (default 24, ge=4, le=120), accuracy_threshold_pct (default 2.0, gt=0.0, le=20.0), max_concurrent_downloads (default 3, ge=1, le=10), sweep_workers (default -1)
    - Add env_prefix="BACKTEST_", env_file=".env" support
    - Add lookforward_candles property (lookforward_hours // 4)
    - Add model_validator for constraint checking
    - _Requirements: 10.1, 10.2, 10.3, 10.4, 10.5, 10.6_

  - [ ]* 1.2 Write property test for invalid configuration rejection
    - **Property 18: Invalid configuration rejection**
    - **Validates: Requirements 10.5**

  - [x] 1.3 Create core data models
    - Create `src/backtest/data_models.py` with dataclasses: CandleData, FundingData, AlertEvent, PerformanceMetrics, BacktestRunResult, SweepConfig, SweepResult
    - Ensure AlertEvent has all fields: timestamp, asset, direction, confluence_score, signal_strengths, entry_price, exit_timestamp, exit_price
    - Ensure PerformanceMetrics has: total_alerts, accuracy_rate, false_positive_rate, average_return, median_return, max_drawdown, average_duration_candles, excluded_alerts
    - _Requirements: 3.5, 3.6, 4.1, 5.1_

- [x] 2. Implement data loading and validation
  - [x] 2.1 Create data loader module
    - Create `src/backtest/data_loader.py` with functions: load_candles(filepath) -> list[CandleData], load_funding_rates(filepath) -> list[FundingData], validate_candles(candles) -> list[str]
    - Implement CSV parsing with proper handling of CRLF/LF line endings
    - Validate monotonically increasing timestamps, no duplicates, positive OHLCV values
    - Validate OHLCV constraint: low <= open <= high, low <= close <= high, volume >= 0
    - Log warnings for gaps larger than 8 hours
    - Validate funding rate bounds (-0.1 to 0.1)
    - Raise ValidationError on fatal issues (non-monotonic timestamps, negative values)
    - _Requirements: 8.1, 8.2, 8.3, 8.4, 8.5, 8.6_

  - [ ]* 2.2 Write property test for candle data validation
    - **Property 1: Candle data validation correctness**
    - **Validates: Requirements 8.1, 8.3**

  - [ ]* 2.3 Write property test for funding rate validation
    - **Property 2: Funding rate validation correctness**
    - **Validates: Requirements 8.5**

  - [ ]* 2.4 Write property test for CSV platform independence
    - **Property 15: CSV platform independence**
    - **Validates: Requirements 8.6**

- [x] 3. Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 4. Implement historical data downloader
  - [x] 4.1 Create async downloader module
    - Create `src/backtest/downloader.py` with async functions: download_candles(assets, start_date, end_date, concurrency, output_dir) -> list[DownloadResult], download_funding_rates(assets, start_date, end_date, concurrency, output_dir) -> list[DownloadResult]
    - Implement Binance spot API pagination (max 1000 candles per request)
    - Implement Binance Futures funding rate API pagination
    - Use asyncio.Semaphore for concurrency limiting (default 3)
    - Implement incremental download: check last timestamp in existing CSV, only fetch newer data
    - Implement exponential backoff retry (max 3 retries, initial 1s delay)
    - Handle zero-candle response with warning log
    - Save to CSV format: data/backtest/{symbol_lower}_4h.csv and data/backtest/{symbol_lower}_funding.csv
    - _Requirements: 1.1, 1.2, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9, 2.1, 2.2, 2.3, 2.4, 2.5_

  - [ ]* 4.2 Write property test for invalid date rejection
    - **Property 14: Invalid date rejection**
    - **Validates: Requirements 1.3**

- [x] 5. Implement sliding window detector runner
  - [x] 5.1 Create detector runner module
    - Create `src/backtest/detector_runner.py` with function: run_sliding_window(candles, funding_rates, detector_type, confluence_threshold, exit_threshold, weights, warmup_bars) -> list[AlertEvent]
    - Import and invoke existing analyzer pure functions from src/top_detector/analyzers/ and src/bottom_detector/analyzers/
    - Import and invoke scorer from src/top_detector/scorer.py and src/bottom_detector/scorer.py
    - Construct input data in format identical to live detector (list of dicts for candles, list of FundingRateEntry for funding rates)
    - Implement sliding window: advance one candle per step starting from warmup_bars index
    - Implement alert trigger: record AlertEvent when confluence score crosses above confluence_threshold from previous score at or below threshold
    - Implement alert exit: record exit when score drops below exit_threshold after alert is active
    - Handle missing funding rate data gracefully (proceed without funding signal)
    - Ensure deterministic output for identical inputs
    - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 3.9, 3.10, 9.1, 9.2, 9.3, 9.4, 9.5, 9.6_

  - [ ]* 5.2 Write property test for sliding window determinism
    - **Property 3: Sliding window determinism**
    - **Validates: Requirements 3.8**

  - [ ]* 5.3 Write property test for alert threshold crossing detection
    - **Property 4: Alert threshold crossing detection**
    - **Validates: Requirements 3.5, 3.6**

  - [ ]* 5.4 Write property test for warmup period respected
    - **Property 5: Warmup period respected**
    - **Validates: Requirements 3.3**

  - [ ]* 5.5 Write property test for backtest-live score equivalence
    - **Property 10: Backtest-live score equivalence**
    - **Validates: Requirements 9.4**

  - [ ]* 5.6 Write property test for runner proceeds without funding data
    - **Property 17: Runner proceeds without funding data**
    - **Validates: Requirements 3.10**

- [x] 6. Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 7. Implement performance metrics calculation
  - [x] 7.1 Create metrics module
    - Create `src/backtest/detector_metrics.py` with pure function: compute_performance_metrics(alerts, candles, detector_type, lookforward_candles, accuracy_threshold_pct) -> PerformanceMetrics
    - Implement accuracy rate: percentage of non-excluded alerts where price moved in predicted direction by at least accuracy_threshold (down for top, up for bottom)
    - Implement false positive rate: percentage where price moved against prediction by more than accuracy_threshold
    - Implement average return: arithmetic mean of ((end_price - trigger_price) / trigger_price) * 100 for bottom, inverse for top
    - Implement median return
    - Implement max drawdown: maximum adverse price movement in lookforward window (highest rise for top, largest drop for bottom)
    - Implement average duration in candles
    - Implement lookforward exclusion: exclude alerts with fewer than lookforward_candles remaining in dataset
    - Handle zero alerts case: return PerformanceMetrics with total_alerts=0 and None for all rate/return metrics
    - _Requirements: 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 4.7, 4.8, 4.9, 4.10_

  - [ ]* 7.2 Write property test for accuracy and false positive rate correctness
    - **Property 6: Metrics accuracy and false positive rate correctness**
    - **Validates: Requirements 4.2, 4.3, 4.7**

  - [ ]* 7.3 Write property test for average return computation
    - **Property 7: Average return computation correctness**
    - **Validates: Requirements 4.4**

  - [ ]* 7.4 Write property test for max drawdown computation
    - **Property 8: Max drawdown computation correctness**
    - **Validates: Requirements 4.5**

  - [ ]* 7.5 Write property test for lookforward exclusion rule
    - **Property 9: Lookforward exclusion rule**
    - **Validates: Requirements 4.9**

- [x] 8. Implement parameter sweep
  - [x] 8.1 Create sweep module
    - Create `src/backtest/sweep.py` with function: run_parameter_sweep(candles, funding_rates, detector_type, sweep_config, lookforward_candles, accuracy_threshold_pct) -> list[SweepResult]
    - Generate all parameter combinations from SweepConfig ranges
    - Validate each combination: exit_threshold < confluence_threshold, all weights >= 0, at least one weight > 0
    - Skip invalid combinations silently, log skip count
    - Enforce max 50,000 total combinations limit
    - Exit with error if all combinations invalid
    - Use multiprocessing.Pool for parallel execution (configurable workers, default CPU-1)
    - Rank results by optimization target (descending for accuracy/return, ascending for false_positive_rate)
    - Break ties by lowest max_drawdown, then alphabetical asset
    - Return top-N results (default 10)
    - Display progress indicator (current/total iterations, ETA)
    - Ensure deterministic rankings
    - _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8, 5.9, 5.10, 5.11_

  - [ ]* 8.2 Write property test for parameter sweep combination validation
    - **Property 11: Parameter sweep combination validation**
    - **Validates: Requirements 5.4, 5.5**

  - [ ]* 8.3 Write property test for sweep ranking correctness
    - **Property 12: Sweep ranking correctness**
    - **Validates: Requirements 5.7**

  - [ ]* 8.4 Write property test for sweep determinism
    - **Property 13: Sweep determinism**
    - **Validates: Requirements 5.11**

- [x] 9. Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 10. Implement reporter and output formatting
  - [x] 10.1 Create reporter module
    - Create `src/backtest/reporter.py` with functions: format_summary_table(results) -> str, export_results_csv(results, output_path), export_alerts_csv(alerts, output_path)
    - Implement ASCII-formatted table with columns: asset, total alerts, accuracy rate (%), average return (%), max drawdown (%), average duration (candles)
    - Format numbers consistently: percentages 2 decimal places, confluence scores 3 decimal places, prices 2 decimal places
    - Create output directory (including parents) if it doesn't exist
    - Handle zero alerts: display message and write headers-only CSV
    - Implement report generation: per-asset metrics, overall weighted averages, best/worst asset by accuracy
    - Implement sweep comparison table showing top-N configurations
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7, 6.8_

  - [ ]* 10.2 Write property test for number formatting consistency
    - **Property 16: Number formatting consistency**
    - **Validates: Requirements 6.4**

- [x] 11. Implement CLI interface
  - [x] 11.1 Create CLI entry point
    - Create `src/backtest_cli_v2.py` with argparse subcommands: download, run, sweep, report
    - Implement `download` subcommand: --start-date (required), --end-date (default today), --assets (default all 11), --concurrency (default 3)
    - Implement `run` subcommand: --detector (required, choices: top/bottom), --assets (default all), --start-date, --end-date, --lookforward (default 24h), --output (optional CSV path)
    - Implement `sweep` subcommand: --detector (required), --assets (default all), --threshold-range (start:end:step), --weight-range (start:end:step), --workers (default CPU-1), --top-n (default 10)
    - Implement `report` subcommand: --results-dir (default data/backtest/), --format (choices: table/csv, default table)
    - Display helpful error messages with usage examples for missing required params
    - Add tqdm progress bars for long-running operations
    - Wire CLI to BacktestSettings (CLI args override env vars)
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 7.8, 10.3_

- [x] 12. Integration wiring and end-to-end flow
  - [x] 12.1 Wire all components together in CLI
    - Connect download subcommand to downloader module with date validation (reject start > end, invalid ISO dates)
    - Connect run subcommand to data_loader → detector_runner → detector_metrics → reporter pipeline
    - Connect sweep subcommand to sweep module with progress display
    - Connect report subcommand to reporter with results directory scanning
    - Implement per-asset error isolation (one asset failing doesn't stop others)
    - Add logging at appropriate levels (ERROR, WARNING, INFO, DEBUG)
    - _Requirements: 1.3, 3.9, 7.1, 7.2, 7.3, 7.4, 7.5_

  - [x] 12.2 Write integration tests for end-to-end flows
    - Test full backtest run with sample data files
    - Test download with mocked Binance API
    - Test sweep execution with small grid
    - Test CSV export and re-import consistency
    - _Requirements: 3.1, 5.1, 6.2_

- [x] 13. Final checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional and can be skipped for faster MVP
- Each task references specific requirements for traceability
- Checkpoints ensure incremental validation
- Property tests validate universal correctness properties from the design document (18 properties total)
- Unit tests validate specific examples and edge cases
- All analyzer logic is reused from existing src/top_detector/ and src/bottom_detector/ modules — no duplication
- The existing src/backtest/ module has runner.py, metrics.py, costs.py — the new implementation creates separate files (detector_runner.py, detector_metrics.py) to avoid conflicts with existing code
- Hypothesis is already configured in the project (.hypothesis/ directory exists)

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.3"] },
    { "id": 1, "tasks": ["1.2", "2.1"] },
    { "id": 2, "tasks": ["2.2", "2.3", "2.4", "4.1"] },
    { "id": 3, "tasks": ["4.2", "5.1"] },
    { "id": 4, "tasks": ["5.2", "5.3", "5.4", "5.5", "5.6", "7.1"] },
    { "id": 5, "tasks": ["7.2", "7.3", "7.4", "7.5", "8.1"] },
    { "id": 6, "tasks": ["8.2", "8.3", "8.4", "10.1"] },
    { "id": 7, "tasks": ["10.2", "11.1"] },
    { "id": 8, "tasks": ["12.1"] },
    { "id": 9, "tasks": ["12.2"] }
  ]
}
```
