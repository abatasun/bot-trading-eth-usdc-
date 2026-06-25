# Implementation Plan: Macro Bottom Detector

## Overview

Implement a standalone macro bottom detection module (`src/macro_bottom_detector/`) that evaluates 11 cryptocurrency assets daily using five macro indicators (MA200 distance, weekly RSI, volatility compression, funding trend, ATH drawdown). The module extends existing fetchers, computes a weighted confluence score, and sends Telegram alerts with a 30-day cooldown per asset.

## Tasks

- [x] 1. Set up module structure and configuration
  - [x] 1.1 Create module directory structure and `__init__.py` files
    - Create `src/macro_bottom_detector/__init__.py` with public exports
    - Create `src/macro_bottom_detector/analyzers/__init__.py` with analyzer exports
    - _Requirements: 18.1_

  - [x] 1.2 Implement `MacroConfig` in `src/macro_bottom_detector/config.py`
    - Implement pydantic-settings class with `MACRO_` env prefix
    - Define all configurable fields with defaults (assets, weights, thresholds, analyzer params, cooldown)
    - Implement `model_validator` methods for weights, ATH drawdown range, weekly RSI range, funding range
    - Implement `parse_assets()` method with alphanumeric validation
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 10.2, 10.7, 11.2, 15.1, 15.2, 15.3, 15.4_

  - [x] 1.3 Implement `MacroState`, `MacroSignalResult`, `MacroConfluenceResult`, and `AssetMacroResult` in `src/macro_bottom_detector/models.py`
    - Define dataclasses for per-asset state, signal results, confluence results, and evaluation results
    - _Requirements: 14.2_

- [x] 2. Extend existing fetchers
  - [x] 2.1 Extend `BinanceCandleFetcher` with `interval` parameter
    - Add `interval` parameter to `__init__` (default "4h") so daily ("1d") and weekly ("1w") intervals are supported
    - Use `self._interval` in the URL query string
    - Ensure existing 4H usage is unaffected (backward compatible default)
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 3.1, 3.2, 18.2, 19.1_

  - [x] 2.2 Extend `FundingRateFetcher` with `limit` parameter
    - Add optional `limit` parameter to `__init__` (default unchanged for existing usage)
    - Use `self._limit` in the API request so macro detector can request 100 entries
    - Ensure existing usage is unaffected (backward compatible default)
    - _Requirements: 4.1, 4.2, 18.3, 19.2_

- [x] 3. Implement signal analyzers
  - [x] 3.1 Implement MA200 distance analyzer in `src/macro_bottom_detector/analyzers/ma200_distance.py`
    - Pure function `analyze_ma200_distance(daily_candles, *, max_distance=0.40) -> MacroSignalResult`
    - Return unavailable if fewer than 200 candles
    - Compute MA200 as mean of 200 close prices
    - Return strength=0.0 if close >= MA200, else `min(1.0, abs(distance) / max_distance)`
    - _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5_

  - [ ]* 3.2 Write property test for MA200 distance analyzer
    - **Property 3: MA200 Signal Strength Correctness**
    - **Property 13: Signal Strength Monotonicity (MA200 case)**
    - **Validates: Requirements 5.1, 5.2, 5.3, 5.4**

  - [x] 3.3 Implement weekly RSI analyzer in `src/macro_bottom_detector/analyzers/weekly_rsi.py`
    - Pure function `analyze_weekly_rsi(weekly_candles, *, rsi_period=14, threshold=30.0, extreme=15.0) -> MacroSignalResult`
    - Return unavailable if fewer than `rsi_period + 2` candles
    - Compute 14-period RSI using Wilder smoothing
    - Return strength=0.0 if RSI >= threshold, else `min(1.0, (threshold - rsi) / (threshold - extreme))`
    - _Requirements: 6.1, 6.2, 6.3, 6.4_

  - [ ]* 3.4 Write property test for weekly RSI analyzer
    - **Property 4: Weekly RSI Signal Strength Correctness**
    - **Property 13: Signal Strength Monotonicity (RSI case)**
    - **Validates: Requirements 6.1, 6.2, 6.3**

  - [x] 3.5 Implement volatility compression analyzer in `src/macro_bottom_detector/analyzers/volatility_compression.py`
    - Pure function `analyze_volatility_compression(daily_candles, *, rolling_window=30, percentile_threshold=0.20) -> MacroSignalResult`
    - Return unavailable if fewer than `2 * rolling_window` candles
    - Compute daily log returns, rolling 30-day std dev, percentile rank of current volatility
    - Return strength=0.0 if percentile >= threshold, else `min(1.0, (threshold - percentile) / threshold)`
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5_

  - [ ]* 3.6 Write property test for volatility compression analyzer
    - **Property 5: Volatility Compression Signal Strength Correctness**
    - **Property 13: Signal Strength Monotonicity (volatility case)**
    - **Validates: Requirements 7.1, 7.2, 7.3, 7.4**

  - [x] 3.7 Implement funding trend analyzer in `src/macro_bottom_detector/analyzers/funding_trend.py`
    - Pure function `analyze_funding_trend(funding_rates, *, threshold=-0.0001, extreme=-0.001, min_days=30) -> MacroSignalResult`
    - Return unavailable if data spans fewer than `min_days` days
    - Compute average funding rate over most recent 30 days
    - Return strength=0.0 if avg_rate >= threshold, else `min(1.0, (threshold - avg_rate) / (threshold - extreme))`
    - _Requirements: 8.1, 8.2, 8.3, 8.4_

  - [ ]* 3.8 Write property test for funding trend analyzer
    - **Property 6: Funding Trend Signal Strength Correctness**
    - **Property 13: Signal Strength Monotonicity (funding case)**
    - **Validates: Requirements 8.1, 8.2, 8.3**

  - [x] 3.9 Implement ATH drawdown analyzer in `src/macro_bottom_detector/analyzers/ath_drawdown.py`
    - Pure function `analyze_ath_drawdown(daily_candles, *, drawdown_min=0.50, drawdown_max=0.85) -> MacroSignalResult`
    - Compute ATH as max of all high prices, drawdown as `(ATH - close) / ATH`
    - Return strength=0.0 if drawdown <= drawdown_min, else `min(1.0, (drawdown - drawdown_min) / (drawdown_max - drawdown_min))`
    - Use available candles as ATH proxy (no minimum candle requirement)
    - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5_

  - [ ]* 3.10 Write property test for ATH drawdown analyzer
    - **Property 7: ATH Drawdown Signal Strength Correctness**
    - **Property 13: Signal Strength Monotonicity (ATH drawdown case)**
    - **Validates: Requirements 9.1, 9.2, 9.3, 9.4**

- [x] 4. Checkpoint - Ensure all analyzer tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 5. Implement scoring and state management
  - [x] 5.1 Implement `MacroConfluenceScorer` in `src/macro_bottom_detector/scorer.py`
    - Pure function `compute_macro_confluence(signals, weights) -> MacroConfluenceResult`
    - Filter to available signals, normalize weights to sum to 1.0 across available signals
    - Return score=0.0 with status="no_data" if no signals available
    - Compute weighted average clamped to [0.0, 1.0]
    - _Requirements: 10.1, 10.3, 10.4, 10.5, 10.6_

  - [ ]* 5.2 Write property tests for MacroConfluenceScorer
    - **Property 8: Confluence Score Output Range**
    - **Property 9: Confluence Score Zero and Max Boundaries**
    - **Property 10: Confluence Score Excludes Unavailable Signals**
    - **Validates: Requirements 10.1, 10.3, 10.4, 10.5, 10.6**

  - [x] 5.3 Implement `MacroStateStore` in `src/macro_bottom_detector/state_store.py`
    - Implement `state_path_for_symbol(symbol)` returning `logs/macro_bottom_state_{symbol_lower}.json`
    - Implement `save_macro_state(state, symbol)` with atomic temp-file-then-replace pattern
    - Implement `load_macro_state(symbol)` with graceful handling of missing/invalid JSON
    - _Requirements: 14.1, 14.2, 14.3, 14.4, 14.5_

  - [ ]* 5.4 Write property test for state persistence round-trip
    - **Property 12: State Persistence Round-Trip**
    - **Validates: Requirements 14.1, 14.2**

- [x] 6. Implement orchestrator and notifications
  - [x] 6.1 Implement `MacroDetector` orchestrator in `src/macro_bottom_detector/detector.py`
    - Implement `__init__` loading config, parsing assets, loading states
    - Implement `evaluate_all(session)` using `asyncio.gather` for parallel asset evaluation
    - Implement `_evaluate_single(symbol, session, eval_timestamp)` fetching data, running analyzers, scoring
    - Implement `should_alert(symbol, eval_timestamp)` checking threshold + cooldown
    - Implement `record_alert(symbol, eval_timestamp)` and `persist_states()`
    - Log summary after each evaluation cycle (success/failed counts)
    - _Requirements: 11.1, 12.1, 12.2, 12.3, 13.1, 13.2, 13.3, 20.1, 20.2, 20.3_

  - [ ]* 6.2 Write property test for alert cooldown enforcement
    - **Property 11: Alert Cooldown Enforcement**
    - **Validates: Requirements 13.2, 13.3**

  - [x] 6.3 Implement `MacroNotifier` in `src/macro_bottom_detector/notifier.py`
    - Implement `from_env()` class method reading TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID
    - Implement `send_macro_alert(symbol, confluence, session)` with distinct "📊 MACRO BOTTOM" format
    - Log warning if credentials missing, no retry on send failure
    - _Requirements: 17.1, 17.2, 17.3, 17.4_

- [x] 7. Implement CLI integration
  - [x] 7.1 Add `--macro` flag to `tick`, `run`, and `status` subcommands in `src/bottom_detector_cli.py`
    - Add `--macro` argument to each subcommand parser
    - Implement `_cmd_tick_macro()` for single evaluation cycle
    - Implement `_cmd_run_macro()` for continuous daily loop (sleep until 00:00 UTC)
    - Implement `_cmd_status_macro()` for table display of all asset states
    - Display symbol, macro score, last alert date, cooldown status per asset
    - _Requirements: 16.1, 16.2, 16.3, 16.4, 12.1, 12.2_

- [x] 8. Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 9. Write remaining tests
  - [ ]* 9.1 Write property test for asset list parsing
    - **Property 1: Asset List Parsing Correctness**
    - **Validates: Requirements 1.2, 1.3**

  - [ ]* 9.2 Write property test for configuration validation
    - **Property 14: Configuration Validation Rejects Invalid Inputs**
    - **Validates: Requirements 10.7, 11.2, 15.3, 15.4**

  - [ ]* 9.3 Write unit tests for edge cases and error handling
    - Test insufficient data for each analyzer (returns unavailable)
    - Test zero/empty candle lists
    - Test exact threshold boundary values
    - Test exact 30-day cooldown boundary (day 29 vs day 30)
    - Test state file missing/corrupt scenarios
    - _Requirements: 3.3, 4.3, 5.5, 6.4, 7.5, 8.4, 14.3, 20.1, 20.2_

  - [ ]* 9.4 Write integration tests with mocked I/O
    - Test parallel evaluation with mocked HTTP responses
    - Test error isolation (one asset failure doesn't affect others)
    - Test CLI `--macro tick` and `--macro status` commands
    - Test Telegram notification format and cooldown suppression
    - _Requirements: 2.4, 2.5, 17.1, 17.3, 20.1, 20.3_

- [x] 10. Final checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional and can be skipped for faster MVP
- Each task references specific requirements for traceability
- Checkpoints ensure incremental validation
- Property tests validate universal correctness properties from the design document (Properties 1-14)
- Unit tests validate specific examples and edge cases
- The module uses Python with pydantic-settings, aiohttp, and hypothesis (all already in project dependencies)
- Existing `src/bottom_detector/` files are NOT modified (module isolation per Requirement 18.4)

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2", "1.3"] },
    { "id": 2, "tasks": ["2.1", "2.2"] },
    { "id": 3, "tasks": ["3.1", "3.3", "3.5", "3.7", "3.9"] },
    { "id": 4, "tasks": ["3.2", "3.4", "3.6", "3.8", "3.10", "5.1", "5.3"] },
    { "id": 5, "tasks": ["5.2", "5.4", "6.1"] },
    { "id": 6, "tasks": ["6.2", "6.3"] },
    { "id": 7, "tasks": ["7.1"] },
    { "id": 8, "tasks": ["9.1", "9.2", "9.3", "9.4"] }
  ]
}
```
