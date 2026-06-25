# Implementation Plan: Multi-Signal Bottom Detector

## Overview

Implement the Multi-Signal Bottom Detector as a new module (`src/bottom_detector/`) that combines four orthogonal market signals (volume accumulation, multi-timeframe RSI divergence, funding rate extremes, exchange outflows) into a confluence score. When the score exceeds a configurable threshold, the detector triggers buys through the existing `accumulator_swing` shallow-buy mechanism. Implementation proceeds from data models and configuration outward through pure-function analyzers, scoring, integration, and CLI.

## Tasks

- [x] 1. Set up module structure, data models, and configuration
  - [x] 1.1 Create `src/bottom_detector/__init__.py` and package structure
    - Create directories: `src/bottom_detector/`, `src/bottom_detector/analyzers/`, `src/bottom_detector/fetchers/`
    - Create `__init__.py` files for each package
    - Export key classes: `BottomDetectorSettings`, `SignalResult`, `ConfluenceResult`, `DetectorState`, `BottomDetector`
    - _Requirements: 10.1_

  - [x] 1.2 Implement `src/bottom_detector/models.py` with core data models
    - Define `SignalResult` dataclass with fields: signal_type, strength (0.0–1.0), available, status, timestamp, metadata
    - Define `FundingRateEntry` dataclass with fields: timestamp, rate
    - Define `FlowEntry` dataclass with fields: timestamp, net_flow
    - Define `ConfluenceResult` dataclass with fields: score, status, signal_strengths, signal_available, effective_weights, excluded_signals, timestamp
    - Define `DetectorState` dataclass with fields: last_eval_timestamp, confluence_score, signal_active, is_buy_active, last_buy_recommendation_ts, last_notification_ts
    - Define `ScorerConfig` dataclass with weight fields (volume, mtf_rsi, funding_rate, exchange_flow)
    - _Requirements: 5.1, 5.10, 6.1, 9.2_

  - [x] 1.3 Implement `src/bottom_detector/config.py` with `BottomDetectorSettings`
    - Use pydantic-settings `BaseSettings` with `BOTTOM_` env prefix and `.env` file support
    - Define all fields with defaults: confluence_threshold=0.65, exit_threshold=0.30, weights, analyzer params
    - Add `model_validator` for exit_threshold < confluence_threshold
    - Add `model_validator` for non-negative weights and at least one weight > 0
    - Add volume analyzer params: vol_ma_period, vol_range_period, vol_threshold, vol_max_ratio, vol_price_percentile_max
    - Add funding rate params: fund_threshold, fund_extreme_rate, fund_staleness_hours
    - Add exchange flow params: flow_threshold_eth, flow_max_outflow_eth, flow_staleness_hours
    - Add MTF RSI params: mtf_alignment_window_days
    - Add integration params: shallow_tranche_pct, flow_api
    - _Requirements: 10.1, 10.2, 10.3, 10.4, 10.5, 10.6_

- [x] 2. Implement Volume Analyzer
  - [x] 2.1 Implement `src/bottom_detector/analyzers/volume.py` with `analyze_volume()` pure function
    - Accept candles list and configuration parameters (volume_ma_period, price_range_period, volume_threshold, volume_max_ratio, price_percentile_max)
    - Validate inputs: >= 100 bars, positive prices, non-negative volume, max_ratio > threshold
    - Compute 20-period volume MA and current volume ratio
    - Compute price percentile: `(close - low_100) / (high_100 - low_100)`
    - Handle flat market (zero price range) → strength=0.0, status="flat_market"
    - Compute strength: `min(1.0, (volume_ratio - threshold) / (max_ratio - threshold))` when conditions met
    - Return SignalResult with appropriate status for all cases
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8_

  - [ ]* 2.2 Write property test for Volume Analyzer signal strength correctness
    - **Property 1: Volume Analyzer Signal Strength Correctness**
    - Generate valid candle arrays (100+ bars, positive prices, non-negative volume) and valid config (max_ratio > threshold)
    - Assert strength in [0.0, 1.0], matches formula when conditions met, 0.0 otherwise
    - Assert timeframe-agnostic behavior (identical results regardless of timestamp spacing)
    - **Validates: Requirements 1.1, 1.2, 1.4, 1.6**

- [x] 3. Implement MTF RSI Analyzer
  - [x] 3.1 Implement `src/bottom_detector/analyzers/mtf_rsi.py` with `analyze_mtf_rsi()` pure function
    - Accept 4H candles list and configuration parameters (rsi_period, pivot_bars, alignment_window_days, min_bars, eval_timestamp)
    - Implement RSI calculation (period 14, Wilder smoothing)
    - Implement candle resampling: 4H → daily (UTC day boundaries), 4H → weekly (Monday-start)
    - Implement pivot-based bullish divergence detection (price lower-low, RSI higher-low) per timeframe
    - Use configurable pivot bars: 5 for 4H, 3 for daily, 2 for weekly
    - Count confirming timeframes within alignment window
    - Map to signal strength: 0 TF=0.0, 1 TF=0.3, 2 TF=0.6, 3 TF=1.0
    - Handle insufficient data per timeframe (exclude from count, note in metadata)
    - Return SignalResult with confirming timeframes in metadata
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 2.8, 2.9, 2.10_

  - [ ]* 3.2 Write property test for MTF RSI signal strength mapping
    - **Property 2: MTF RSI Signal Strength Mapping**
    - Assert strength exactly matches: 0 TF=0.0, 1 TF=0.3, 2 TF=0.6, 3 TF=1.0
    - **Validates: Requirements 2.2, 2.3, 2.8**

  - [ ]* 3.3 Write property test for MTF RSI determinism
    - **Property 3: MTF RSI Determinism**
    - Generate valid candle arrays (50+ bars, positive prices), run twice, assert identical results
    - **Validates: Requirements 2.7**

  - [ ]* 3.4 Write property test for MTF RSI resampling invariants
    - **Property 4: MTF RSI Resampling Invariants**
    - Generate valid 4H candles, resample to daily, assert: daily high = max(4H highs), daily low = min(4H lows), daily volume = sum(4H volumes), daily open = first 4H open, daily close = last 4H close
    - **Validates: Requirements 2.6**

- [x] 4. Implement Funding Rate Analyzer
  - [x] 4.1 Implement `src/bottom_detector/analyzers/funding.py` with `analyze_funding_rate()` pure function
    - Accept list of FundingRateEntry, eval_timestamp, and configuration parameters
    - Find most recent entry by timestamp
    - Handle empty list or stale data (> staleness_hours) → unavailable
    - If rate >= threshold → strength=0.0
    - Compute strength: `min(1.0, (threshold - rate) / (threshold - extreme_rate))`
    - Apply 1.5x multiplier (capped at 1.0) when 3+ consecutive negative rates spaced <= 9h apart
    - Return SignalResult with appropriate status
    - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6_

  - [ ]* 4.2 Write property test for Funding Rate signal strength correctness
    - **Property 5: Funding Rate Signal Strength Correctness**
    - Generate valid funding rate entries within staleness window with rate < threshold
    - Assert strength matches formula, 1.5x multiplier applied correctly, capped at 1.0
    - Assert strength=0.0 when rate >= threshold
    - **Validates: Requirements 3.1, 3.2, 3.3, 3.6**

- [x] 5. Implement Exchange Flow Analyzer
  - [x] 5.1 Implement `src/bottom_detector/analyzers/exchange_flow.py` with `analyze_exchange_flow()` pure function
    - Accept list of FlowEntry, eval_timestamp, and configuration parameters
    - Validate data availability: non-empty, recent enough, >= 24 points, >= 20h span
    - Compute 24h net flow (sum of entries within last 24h UTC window)
    - If net flow >= 0 or |net_flow| < threshold → strength=0.0
    - Compute strength: `min(1.0, (|net_flow| - threshold) / (max_outflow - threshold))`
    - Apply 1.3x multiplier (capped at 1.0) when net flow negative for 3+ consecutive UTC days
    - Return SignalResult with appropriate status
    - _Requirements: 4.1, 4.2, 4.3, 4.4, 4.5, 4.6_

  - [ ]* 5.2 Write property test for Exchange Flow signal strength correctness
    - **Property 6: Exchange Flow Signal Strength Correctness**
    - Generate valid flow data (>= 24 points, >= 20h span, recent), with negative net flow > threshold
    - Assert strength matches formula, 1.3x multiplier applied correctly, capped at 1.0
    - Assert strength=0.0 when net flow >= 0 or below threshold
    - **Validates: Requirements 4.1, 4.2, 4.3**

- [x] 6. Checkpoint - Ensure all analyzer tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 7. Implement Confluence Scorer
  - [x] 7.1 Implement `src/bottom_detector/scorer.py` with `compute_confluence()` pure function
    - Accept dict of signal_type→SignalResult and ScorerConfig
    - Validate weights (all >= 0, raise ValueError if negative)
    - Filter to available signals only
    - Handle no available signals → score=0.0, status="no_data"
    - Handle zero sum of available weights → score=0.0, status="zero_weights"
    - Compute weighted average: sum(weight_i × strength_i) / sum(weight_i) for available signals
    - Return ConfluenceResult with effective weights, excluded signals, metadata
    - _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8, 5.9, 5.10, 13.1, 13.2, 13.3, 13.4, 13.5_

  - [ ]* 7.2 Write property tests for Confluence Scorer
    - **Property 7: Confluence Score Output Range** — score always in [0.0, 1.0]
    - **Property 8: Confluence Score Bounded by Input Range** — min(strengths) <= score <= max(strengths)
    - **Property 9: Confluence Score Excludes Unavailable Signals** — same result with/without unavailable signals
    - **Property 10: Confluence Score Determinism** — bit-identical results on same inputs
    - **Property 17: Weight Normalization** — effective weights sum to 1.0
    - **Property 18: Zero-Input Property** — all strengths 0.0 → score 0.0
    - **Property 19: Max-Input Property** — all strengths 1.0 → score 1.0
    - **Property 20: Monotonicity** — increasing one strength never decreases score
    - **Property 21: Zero-Exclusion Property** — excluding strength=0.0 signal doesn't decrease score
    - **Property 22: Single-Signal Identity** — one available signal → score equals its strength
    - **Validates: Requirements 5.2, 5.3, 5.8, 5.9, 10.6, 13.1, 13.2, 13.3, 13.4, 13.5**

- [x] 8. Implement Serialization
  - [x] 8.1 Implement `src/bottom_detector/serialization.py` with serialize/deserialize for ConfluenceResult
    - Serialize ConfluenceResult to JSON with: score, timestamp (ISO 8601 UTC with ms), signal_strengths, signal_statuses, effective_weights, metadata (excluded_signals, exclusion_reasons)
    - Deserialize JSON back to ConfluenceResult with validation (score in 0.0–1.0, strengths in 0.0–1.0, weights non-negative)
    - Raise ValueError on malformed JSON, type mismatches, missing required fields
    - Ignore unknown fields during deserialization
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5_

  - [ ]* 8.2 Write property tests for serialization
    - **Property 11: Serialization Round-Trip** — serialize then deserialize produces equal object (floats to 10 decimal digits)
    - **Property 12: Deserialization Ignores Unknown Fields** — extra fields don't cause errors
    - **Validates: Requirements 6.3, 6.5**

- [x] 9. Implement State Store
  - [x] 9.1 Implement `src/bottom_detector/state_store.py` with atomic JSON persistence
    - Implement `save_state(state: DetectorState)` with atomic write (temp file + replace)
    - Implement `load_state() -> DetectorState | None` with JSON parse and validation
    - State file path: `logs/bottom_detector_state.json`
    - Handle missing/invalid JSON → return None (fresh state)
    - Handle filesystem write errors → log error, retain in memory, retry next cycle
    - Include version field in persisted JSON
    - _Requirements: 9.2, 9.3, 9.4, 9.5, 9.7_

  - [ ]* 9.2 Write property test for state persistence round-trip
    - **Property 16: State Persistence Round-Trip** — save then load produces equivalent state
    - **Validates: Requirements 9.2**

- [x] 10. Checkpoint - Ensure scorer, serialization, and state store tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 11. Implement Data Fetchers
  - [x] 11.1 Implement `src/bottom_detector/fetchers/funding_rate.py`
    - Fetch ETH perpetual futures funding rates from Binance Futures API (primary)
    - Implement Bybit fallback on primary failure/timeout (15s timeout)
    - Validate response: rate between -0.1 and 0.1
    - Cache fetched data for 8 hours
    - Mark signal unavailable if all sources exhausted
    - Never use stale cached data on fresh fetch failure
    - _Requirements: 8.1, 8.3, 8.5, 8.6, 8.7, 8.8_

  - [x] 11.2 Implement `src/bottom_detector/fetchers/exchange_flow.py`
    - Fetch exchange net flow data from configurable API endpoint (BOTTOM_FLOW_API env var)
    - 15-second timeout
    - Validate response: numeric net flow value
    - Cache fetched data for 24 hours
    - Mark signal unavailable on error/timeout/missing auth
    - Never use stale cached data on fresh fetch failure
    - _Requirements: 8.2, 8.4, 8.5, 8.6, 8.7, 8.8_

- [x] 12. Implement Bottom Detector Orchestrator
  - [x] 12.1 Implement `src/bottom_detector/detector.py` with `BottomDetector` class
    - `__init__`: accept BottomDetectorSettings and DetectorState
    - `evaluate()`: run all analyzers with provided data, compute confluence score
    - `should_buy()`: hysteresis logic — True when score > entry_threshold (or still active above exit_threshold)
    - `compute_tranche_size()`: shallow_tranche_pct × score × usdc_balance, subject to min_trade_usd
    - Separate data fetching from analysis (fetched data passed as arguments)
    - _Requirements: 7.1, 7.2, 7.3, 7.5, 7.6, 9.1_

  - [ ]* 12.2 Write property test for hysteresis state machine
    - **Property 13: Hysteresis State Machine** — buy-active transitions only on threshold crossings, unchanged between thresholds
    - **Validates: Requirements 7.1, 7.3**

  - [ ]* 12.3 Write property test for no-sells invariant
    - **Property 14: No Sells Invariant** — detector never emits sell action
    - **Validates: Requirements 7.5**

  - [ ]* 12.4 Write property test for emergency stop suppression
    - **Property 15: Emergency Stop Suppresses All Recommendations** — emergency_stopped=True → zero buy recommendations
    - **Validates: Requirements 7.6**

- [x] 13. Implement Swing Policy Bridge (Integration)
  - [x] 13.1 Implement `src/bottom_detector/integration.py` with `SwingPolicyBridge`
    - `submit_buy_recommendation()`: check swing policy safety guards (emergency stop, cooldown, daily limit, min trade size)
    - Construct shallow-buy request and let swing policy validate
    - Return SwingDecision with action and metadata
    - Do NOT bypass any existing safety logic
    - _Requirements: 7.1, 7.2, 7.4, 7.6_

- [x] 14. Implement Telegram Notifications
  - [x] 14.1 Implement `src/bottom_detector/notifier.py` with notification logic
    - Notify on threshold crossing (score rises above entry_threshold from below)
    - Include: Confluence_Score (3 decimal places), contributing signal names with strengths, action "BUY"
    - Deduplicate: no additional notifications while score remains above threshold
    - Graceful degradation: operate without notifications if credentials missing (log warning at startup)
    - On send failure: log warning, continue operation, no retry
    - _Requirements: 11.1, 11.2, 11.3, 11.4, 11.5, 11.6_

- [x] 15. Checkpoint - Ensure integration and orchestrator tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 16. Implement CLI Entry Point
  - [x] 16.1 Implement `src/bottom_detector_cli.py` with subcommands
    - `run`: continuous evaluation loop aligned to 4H UTC boundaries (00:00, 04:00, 08:00, 12:00, 16:00, 20:00)
    - `tick`: single evaluation cycle, persist state, exit 0 on success / non-zero on failure
    - `status`: print last eval timestamp, confluence score, signal strengths, buy active status, thresholds
    - `backtest`: accept --start-date/--end-date or --data-file, run historical scoring, report buy signal count, avg score, bottom overlap %
    - Handle SIGINT gracefully (persist state, exit 0)
    - Handle missing/invalid state file gracefully
    - Log each evaluation result at INFO level
    - _Requirements: 12.1, 12.2, 12.3, 12.4, 12.5, 12.6_

  - [x] 16.2 Implement evaluation loop scheduling in `src/bottom_detector/detector.py`
    - Align evaluations to 4H UTC boundaries
    - Begin evaluation within 30 seconds after boundary time
    - Skip re-evaluation if last eval < 4h old on restart
    - Persist state after each evaluation cycle
    - _Requirements: 9.1, 9.4, 9.6_

- [x] 17. Implement Logging
  - [x] 17.1 Add structured logging to Bottom Detector
    - Log at INFO per evaluation: UTC timestamp, Confluence_Score (3dp), signal strengths (3dp), available count, buy recommendation emitted
    - Log at WARNING: unavailable signals with error reason (truncated 200 chars)
    - Log at WARNING: state file write failures
    - Log at WARNING: Telegram send failures
    - _Requirements: 11.1, 11.5, 11.6, 9.7_

- [x] 18. Final checkpoint - Full integration verification
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional and can be skipped for faster MVP
- Each task references specific requirements for traceability
- Checkpoints ensure incremental validation
- Property tests validate the 22 universal correctness properties defined in the design
- Unit tests validate specific examples and edge cases
- The implementation uses Python with pydantic-settings, numpy, aiohttp, and hypothesis
- Follow existing `accumulator_swing` patterns for state_store, CLI structure, and runner loop
- All analyzers are pure functions (no I/O) — data fetching is isolated in the fetchers layer

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.2", "1.3"] },
    { "id": 1, "tasks": ["2.1", "3.1", "4.1", "5.1"] },
    { "id": 2, "tasks": ["2.2", "3.2", "3.3", "3.4", "4.2", "5.2"] },
    { "id": 3, "tasks": ["7.1"] },
    { "id": 4, "tasks": ["7.2", "8.1", "9.1"] },
    { "id": 5, "tasks": ["8.2", "9.2", "11.1", "11.2"] },
    { "id": 6, "tasks": ["12.1"] },
    { "id": 7, "tasks": ["12.2", "12.3", "12.4", "13.1", "14.1"] },
    { "id": 8, "tasks": ["16.1", "16.2", "17.1"] }
  ]
}
```
