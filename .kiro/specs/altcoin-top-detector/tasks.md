# Implementation Plan: Altcoin Top Detector

## Overview

Implement the Altcoin Top Detector as the inverse complement of the existing Multi-Asset Bottom Detector. The implementation follows the same architecture (pure-function analyzers → confluence scorer → orchestrator → notifier) but with inverted signal logic for detecting overbought/overextended conditions. All analyzers are pure functions testable with Hypothesis. The detector reuses existing Binance fetchers and follows the `src/bottom_detector/` module layout.

## Tasks

- [x] 1. Set up project structure, data models, and configuration
  - [x] 1.1 Create `src/top_detector/` directory structure with `__init__.py`, `models.py`, `config.py`, and `analyzers/__init__.py`
    - Create `src/top_detector/__init__.py` (empty or with version)
    - Create `src/top_detector/analyzers/__init__.py` (empty)
    - In `models.py`: define `TopDetectorState` dataclass (version, last_eval_timestamp, confluence_score, signal_active, is_alert_active, last_notification_ts, updated_at)
    - In `models.py`: define `TopScorerConfig` dataclass with 5 signal weights (defaults: rsi=0.25, ema=0.25, funding=0.20, divergence=0.15, bollinger=0.15)
    - In `models.py`: define `ConfluenceResult` dataclass (score, status, signal_details, effective_weights)
    - Reuse `SignalResult` from `src/bottom_detector/models.py`
    - _Requirements: 10.5, 12.1, 12.6_

  - [x] 1.2 Implement `TopDetectorSettings` in `config.py` using pydantic-settings with `TOP_` prefix
    - Define all configurable parameters (thresholds, weights, RSI params, EMA params, funding params, divergence params, BB params, multi_assets)
    - Implement `_validate_thresholds` model validator (exit_threshold < confluence_threshold)
    - Implement `_validate_weights` model validator (no negative weights, at least one > 0)
    - Implement asset list parsing with alphanumeric validation
    - _Requirements: 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 1.5, 1.6_

  - [x]* 1.3 Write property tests for configuration validation and asset list parsing
    - **Property 16: Configuration Validation Rejects Invalid Configs**
    - **Property 17: Asset List Parsing Correctness**
    - **Validates: Requirements 11.3, 11.4, 11.5, 1.5, 1.6**

- [x] 2. Implement RSI Overbought Analyzer
  - [x] 2.1 Implement `analyze_rsi_overbought` pure function in `src/top_detector/analyzers/rsi_overbought.py`
    - Implement RSI(14) calculation using Wilder smoothing
    - Implement 4H-to-Daily resampling (UTC day boundaries: daily high=max, low=min, volume=sum, open=first, close=last)
    - Implement 4H-to-Weekly resampling (Monday-start)
    - Count confirming timeframes and map to strength: {0: 0.0, 1: 0.3, 2: 0.6, 3: 1.0}
    - Handle insufficient data (< 50 bars) → strength=0.0, status="insufficient_data"
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 2.6_

  - [x]* 2.2 Write property tests for RSI Overbought Analyzer
    - **Property 1: RSI Overbought Signal Strength Mapping**
    - **Property 2: RSI Overbought Analyzer Determinism**
    - **Property 3: 4H to Daily Resampling Invariants**
    - **Validates: Requirements 2.1, 2.2, 2.3, 2.6, 2.7**

- [x] 3. Implement EMA Overextension Analyzer
  - [x] 3.1 Implement `analyze_ema_overextension` pure function in `src/top_detector/analyzers/ema_overextension.py`
    - Compute EMA50 on close prices
    - Calculate overextension_pct = (close - ema50) / ema50 * 100
    - Return strength=0.0 when close <= EMA50 or overextension_pct < min_threshold
    - Linear scaling between min_threshold and max_threshold, capped at 1.0
    - Handle insufficient data (< 60 bars) → strength=0.0, status="insufficient_data"
    - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6_

  - [x]* 3.2 Write property test for EMA Overextension Analyzer
    - **Property 4: EMA Overextension Signal Strength Correctness**
    - **Validates: Requirements 3.1, 3.2, 3.3, 3.6**

- [x] 4. Implement Funding Rate Positive Analyzer
  - [x] 4.1 Implement `analyze_funding_rate_positive` pure function in `src/top_detector/analyzers/funding_positive.py`
    - Handle empty list → unavailable
    - Check staleness (most recent entry > staleness_hours from eval_timestamp → unavailable)
    - Return strength=0.0 when rate <= threshold
    - Compute strength = min(1.0, (rate - threshold) / (extreme_rate - threshold))
    - Apply 1.5x multiplier when 3+ consecutive positive rates (each spaced <= max_gap_hours)
    - Cap final strength at 1.0
    - _Requirements: 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 4.7_

  - [x]* 4.2 Write property tests for Funding Rate Positive Analyzer
    - **Property 5: Funding Rate Positive Signal Strength Correctness**
    - **Property 6: Funding Rate Consecutive Positive Multiplier**
    - **Validates: Requirements 4.1, 4.2, 4.3, 4.4**

- [x] 5. Implement Bearish Divergence Analyzer
  - [x] 5.1 Implement `analyze_bearish_divergence` pure function in `src/top_detector/analyzers/bearish_divergence.py`
    - Compute RSI(14) on close prices
    - Find pivot highs in price (swing highs using pivot_lookback bars on each side)
    - Find pivot highs in RSI
    - Detect bearish divergence (price higher high + RSI lower high within divergence_window)
    - Compute strength = min(1.0, rsi_decline / max_rsi_decline)
    - Apply 1.3x volume divergence multiplier when newer high has lower volume, cap at 1.0
    - Handle insufficient data (< 50 bars) and no divergence detected
    - _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5, 5.6_

  - [x]* 5.2 Write property tests for Bearish Divergence Analyzer
    - **Property 7: Bearish Divergence Signal Strength Correctness**
    - **Property 8: Bearish Divergence Volume Multiplier**
    - **Validates: Requirements 5.1, 5.3, 5.4, 5.6**

- [x] 6. Implement Bollinger Band Analyzer
  - [x] 6.1 Implement `analyze_bollinger_band` pure function in `src/top_detector/analyzers/bollinger_band.py`
    - Compute 20-period SMA and standard deviation of close prices
    - Calculate upper_band = sma + std_multiplier * std_dev
    - Calculate band_width = 2 * std_multiplier * std_dev
    - Return strength=0.0 when close <= upper_band
    - Compute strength = min(1.0, (close - upper_band) / (band_width * breach_scale)) when above
    - Handle flat market (std_dev == 0) → strength=0.0, status="flat_market"
    - Handle insufficient data (< 30 bars) → strength=0.0, status="insufficient_data"
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.6_

  - [x]* 6.2 Write property test for Bollinger Band Analyzer
    - **Property 9: Bollinger Band Signal Strength Correctness**
    - **Validates: Requirements 6.1, 6.2, 6.3**

- [x] 7. Checkpoint - Ensure all analyzer tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 8. Implement Confluence Scorer
  - [x] 8.1 Implement `compute_top_confluence` pure function in `src/top_detector/scorer.py`
    - Filter to available signals only
    - If no available signals: score=0.0, status="no_data"
    - Compute weighted sum / sum of available weights (redistribute unavailable weights)
    - Return ConfluenceResult with score, status, signal details, effective weights
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 7.8_

  - [x]* 8.2 Write property tests for Confluence Scorer
    - **Property 10: Confluence Score Output Range**
    - **Property 11: Confluence Score Bounded by Input Range**
    - **Property 12: Confluence Score Excludes Unavailable Signals**
    - **Property 13: Confluence Score Determinism**
    - **Validates: Requirements 7.1, 7.3, 7.5, 7.6, 7.7**

- [x] 9. Implement State Store
  - [x] 9.1 Implement `TopDetectorStateStore` in `src/top_detector/state_store.py`
    - Load state from `logs/top_detector_state_{symbol_lower}.json`
    - Handle missing file (fresh state) and invalid JSON (fresh state + log info)
    - Save state using atomic write pattern (write to temp file then rename)
    - Serialize/deserialize TopDetectorState to/from JSON
    - _Requirements: 10.1, 10.2, 10.3, 10.4, 10.5_

  - [x]* 9.2 Write property test for state persistence round-trip
    - **Property 15: State Persistence Round-Trip**
    - **Validates: Requirements 10.6**

- [x] 10. Implement TopDetector orchestrator and notification hysteresis
  - [x] 10.1 Implement `TopDetector` class in `src/top_detector/detector.py`
    - Constructor accepts TopDetectorSettings and TopDetectorState
    - `evaluate()` method: run all 5 analyzers, compute confluence score
    - `is_alert_triggered()` method: hysteresis logic (alert when score > threshold, reset when score < exit_threshold)
    - Update state after each evaluation (confluence_score, signal_active, is_alert_active, timestamps)
    - _Requirements: 1.1, 1.2, 8.2, 8.3, 9.3_

  - [x]* 10.2 Write property test for notification hysteresis state machine
    - **Property 14: Notification Hysteresis State Machine**
    - **Validates: Requirements 8.2, 8.3**

- [x] 11. Implement TopDetectorNotifier
  - [x] 11.1 Implement `TopDetectorNotifier` in `src/top_detector/notifier.py`
    - Send Telegram notification with: asset symbol, score (3 decimal places), signal names+strengths, "POTENTIAL TOP"
    - Per-asset deduplication (only notify on threshold crossing, reset on exit)
    - Handle missing Telegram credentials (log warning, operate without notifications)
    - Handle send failures (log warning, continue without retry)
    - _Requirements: 8.1, 8.2, 8.3, 8.4, 8.5_

- [x] 12. Implement MultiAssetTopDetector
  - [x] 12.1 Implement `MultiAssetTopDetector` in `src/top_detector/multi.py`
    - Constructor accepts TopDetectorSettings and asset list
    - `evaluate_all()` async method: evaluate all assets concurrently using asyncio.gather with return_exceptions
    - Independent error handling per asset (failure on one does not block others)
    - Fetch 4H candles and funding rates using existing fetchers from `src/bottom_detector/fetchers/`
    - Log warning and skip evaluation for assets with fetch failures
    - Persist state for each asset independently via StateStore
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 12.2, 12.3_

- [x] 13. Checkpoint - Ensure all core logic tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 14. Implement CLI entry point and scheduling
  - [x] 14.1 Implement `src/top_detector_cli.py` with subcommands: tick, run, status
    - `tick`: single evaluation cycle (evaluate all assets once and exit)
    - `run`: continuous loop mode (calculate next 4H boundary, sleep, evaluate, repeat)
    - `status`: print current state for all assets from persisted JSON files
    - Implement 4H UTC boundary calculation (next of 00:00, 04:00, 08:00, 12:00, 16:00, 20:00)
    - Log performance warning if evaluation cycle exceeds 120 seconds
    - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 12.4_

  - [x]* 14.2 Write property test for 4H boundary calculation
    - **Property 18: 4H Boundary Calculation**
    - **Validates: Requirements 9.1**

  - [x]* 14.3 Write integration tests for full evaluation pipeline
    - Test multi-asset evaluation with mocked fetchers (one asset failing, others succeed)
    - Test notification deduplication across multiple evaluation cycles
    - Test state persistence (save, restart, load, verify continuity)
    - _Requirements: 1.3, 1.4, 8.2, 10.3_

- [x] 15. Final checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional and can be skipped for faster MVP
- Each task references specific requirements for traceability
- Checkpoints ensure incremental validation
- Property tests validate universal correctness properties from the design document (18 properties total)
- Unit tests validate specific examples and edge cases
- All analyzers are pure functions — no mocking needed for property tests
- Reuses existing `SignalResult` from `src/bottom_detector/models.py` and fetchers from `src/bottom_detector/fetchers/`
- Test files: `tests/test_top_detector_properties.py` (property tests), `tests/test_top_detector_unit.py` (unit tests), `tests/test_top_detector_integration.py` (integration tests)

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.2"] },
    { "id": 1, "tasks": ["1.3", "2.1", "3.1", "4.1", "5.1", "6.1"] },
    { "id": 2, "tasks": ["2.2", "3.2", "4.2", "5.2", "6.2", "8.1"] },
    { "id": 3, "tasks": ["8.2", "9.1"] },
    { "id": 4, "tasks": ["9.2", "10.1"] },
    { "id": 5, "tasks": ["10.2", "11.1", "12.1"] },
    { "id": 6, "tasks": ["14.1"] },
    { "id": 7, "tasks": ["14.2", "14.3"] }
  ]
}
```
