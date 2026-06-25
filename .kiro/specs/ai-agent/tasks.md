# Implementation Plan: Trading Decision Agent

## Overview

Implement a Trading Decision Agent that aggregates signals from 6 existing trading strategies (Regime Detector, Bottom Detector Multi, Bottom Detector Macro, RSI Divergence, ML Classifier, Price Action) into unified buy/sell/hold decisions with confidence scoring and intelligent position sizing. The agent operates on ETH/USDC pair on Base L2, writing decisions to `logs/ai_agent_decision.json` for consumption by the execution layer.

## Tasks

- [x] 1. Set up project structure and core data models
  - [x] 1.1 Create `src/ai_agent/models.py` with all shared data models
    - Define enums: `SignalDirection` (bullish/bearish/neutral), `TradeAction` (buy/sell/hold)
    - Define dataclasses: `NormalizedSignal`, `SignalBundle`, `ScoreResult`, `SizeResult`, `DecisionOutput`, `PortfolioSnapshot`, `TradeOutcome`, `AgentState`, `PerformanceSummary`, `AgentConfig`
    - Include field defaults and validation logic for `AgentConfig` (weights sum to 1.0, thresholds in range)
    - _Requirements: 1.2, 2.1, 3.4, 4.1, 5.7, 6.2_

  - [x]* 1.2 Write property test for signal normalization validity (Property 11)
    - **Property 11: Signal Normalization Validity**
    - Test that for any raw signal, normalized output has direction in {bullish, bearish, neutral}, strength in [0.0, 1.0], non-empty source, and valid timestamp
    - **Validates: Requirements 1.2**

  - [x] 1.3 Create `src/ai_agent/config_manager.py` with JSON config load/reload
    - Implement `ConfigManager` class with `load()`, `check_reload()`, and `_validate()` methods
    - Create default config at `config/ai_agent_config.json` if missing
    - Implement hot-reload detection (file mtime check within 60 seconds)
    - Validate weights sum to 1.0 (±0.01), thresholds in [0.0, 1.0], cooldowns non-negative
    - Reject invalid configs and retain previous valid config
    - Log config changes with previous and new values
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.6_

  - [x]* 1.4 Write property test for config validation (Property 8)
    - **Property 8: Config Validation Rejects Invalid Configs**
    - Test that for any config where weights don't sum to 1.0, thresholds outside [0.0, 1.0], or negative cooldowns, the config manager rejects and retains previous config
    - **Validates: Requirements 6.4**

- [x] 2. Implement signal adapters and aggregation
  - [x] 2.1 Create `src/ai_agent/signal_adapters.py` with all 6 signal adapters
    - Implement `SignalAdapter` protocol with `source_id` and `async fetch()` method
    - Implement `RegimeDetectorAdapter` (reads from in-process RegimeDetector instance)
    - Implement `BottomDetectorMultiAdapter` (reads `logs/bottom_detector_state.json`)
    - Implement `BottomDetectorMacroAdapter` (reads `logs/macro_bottom_state.json`)
    - Implement `RSIDivergenceAdapter` (reads from in-process RSIDivergenceDetector)
    - Implement `MLClassifierAdapter` (reads from in-process MLRegimeClassifier)
    - Implement `PriceActionAdapter` (computes signals from candle data)
    - Each adapter normalizes raw data to `NormalizedSignal` format
    - _Requirements: 1.1, 1.2, 1.3, 7.1_

  - [x] 2.2 Create `src/ai_agent/signal_aggregator.py` with collection and normalization
    - Implement `SignalAggregator` class with `async collect(timeout_sec=5.0)` method
    - Collect signals from all registered adapters with 5-second timeout
    - Mark unavailable sources and use last-known-good values (< 1 hour old)
    - Exclude sources with no valid signal and adjust weights proportionally
    - Emit consolidated `SignalBundle` with all signals, timestamps, and availability status
    - _Requirements: 1.1, 1.3, 1.4, 1.5, 1.6_

  - [x]* 2.3 Write property test for weight normalization (Property 2)
    - **Property 2: Weight Normalization**
    - Test that for any subset of available sources (≥1), proportionally adjusted weights sum to 1.0 (±0.001)
    - **Validates: Requirements 1.4, 1.5**

- [x] 3. Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 4. Implement composite score calculation
  - [x] 4.1 Create `src/ai_agent/composite_scorer.py` with weighted score calculation
    - Implement `CompositeScorer` class with `calculate(bundle, config)` method
    - Step 1: Compute weighted sum of signal directions × strengths
    - Step 2: Apply multi-timeframe confluence bonus (+20% if 1H and 4H agree)
    - Step 3: Apply regime bias (+0.1 for TRENDING_UP conf>0.7, -0.1 for TRENDING_DOWN conf>0.7)
    - Step 4: Apply conflict penalty (-30% if >50% of sources disagree with strength>0.5)
    - Step 5: Clamp final score to [-1.0, +1.0]
    - Return `ScoreResult` with full breakdown for logging
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 2.6_

  - [x]* 4.2 Write property test for composite score range invariant (Property 1)
    - **Property 1: Composite Score Range Invariant**
    - Test that for any valid signal bundle with arbitrary directions, strengths, weights, bonuses, biases, and penalties, the composite score is always in [-1.0, +1.0]
    - **Validates: Requirements 2.1, 2.2, 2.3, 2.4**

- [x] 5. Implement decision generation and position sizing
  - [x] 5.1 Create `src/ai_agent/decision_generator.py` with threshold logic and overrides
    - Implement `DecisionGenerator` class with `generate(score, state, portfolio, config)` method
    - Rule 1: Check emergency stop (output hold if active)
    - Rule 2: Check cooldown (suppress to hold if within cooldown period)
    - Rule 3: Apply threshold comparison (buy if score > +threshold, sell if < -threshold, else hold)
    - Rule 4: Portfolio override (no ETH → can't sell, USDC < 10 → can't buy)
    - Rule 5: Calculate position size via PositionSizer
    - Rule 6: Build reasoning string (max 500 chars, top contributing factors)
    - Generate unique `decision_id` and populate full `DecisionOutput`
    - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 7.7_

  - [x]* 5.2 Write property test for threshold-to-action mapping (Property 3)
    - **Property 3: Threshold-to-Action Mapping**
    - Test that for any composite score and threshold, action is "buy" iff score > +threshold, "sell" iff score < -threshold, "hold" otherwise (no overrides/cooldowns)
    - **Validates: Requirements 3.1, 3.2, 3.3**

  - [x]* 5.3 Write property test for cooldown enforcement (Property 4)
    - **Property 4: Cooldown Enforcement**
    - Test that for any decision history where last buy/sell at time T, and current time T+Δ where Δ < cooldown, the action is suppressed to "hold"
    - **Validates: Requirements 3.5, 3.6**

  - [x]* 5.4 Write property test for portfolio override correctness (Property 5)
    - **Property 5: Portfolio Override Correctness**
    - Test that ETH=0 overrides sell to hold, and USDC<10 overrides buy to hold
    - **Validates: Requirements 3.7, 3.8**

  - [x]* 5.5 Write property test for emergency stop (Property 10)
    - **Property 10: Emergency Stop Produces Hold**
    - Test that when emergency_stopped flag is active, output is always "hold" regardless of score/confidence
    - **Validates: Requirements 7.7**

  - [x] 5.6 Create `src/ai_agent/position_sizer.py` with size calculation logic
    - Implement `PositionSizer` class with `calculate(action, confidence, regime, regime_confidence, portfolio, config)` method
    - Linear scaling: min_size_pct at threshold, max_size_pct at confidence 1.0
    - Regime adjustments: VOLATILE -30%, TRENDING_UP+buy +20% (capped at max)
    - Exposure adjustments: >70% exposure reduces buy 50%/boosts sell 25%; <30% boosts buy 25%/reduces sell 50%
    - Enforce absolute max (30% of available balance)
    - Enforce absolute min (10 USDC equivalent); override to hold if below
    - Return `SizeResult` with full breakdown
    - _Requirements: 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 4.7_

  - [x]* 5.7 Write property test for position size bounds invariant (Property 6)
    - **Property 6: Position Size Bounds Invariant**
    - Test that for any confidence, regime, and exposure combination, size never exceeds 30% and triggers hold if below 10 USDC
    - **Validates: Requirements 4.4, 4.5**

  - [x]* 5.8 Write property test for linear size scaling (Property 7)
    - **Property 7: Linear Size Scaling**
    - Test that base size = min_size + (confidence - threshold) / (1.0 - threshold) * (max_size - min_size) for confidence in [threshold, 1.0]
    - **Validates: Requirements 4.1**

- [x] 6. Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 7. Implement trade journal and performance tracking
  - [x] 7.1 Create `src/ai_agent/trade_journal.py` with CSV logging and hit rate calculation
    - Implement `TradeJournal` class with append-only CSV at `logs/trade_journal.csv`
    - Implement `record_decision(decision, signals)` returning unique decision_id
    - Implement `record_outcome(decision_id, outcome)` for 24h outcome tracking
    - Implement `get_hit_rate(source, window_days=30)` for rolling hit rate per source
    - Implement `get_performance_summary()` returning `PerformanceSummary`
    - Use atomic writes (write to temp file → rename) to prevent corruption
    - _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7_

  - [x]* 7.2 Write property test for hit rate calculation (Property 9)
    - **Property 9: Hit Rate Calculation**
    - Test that for any sequence of outcomes within 30 days, hit rate = profitable_count / total_count (±float tolerance)
    - **Validates: Requirements 5.3**

- [x] 8. Implement orchestrator, CLI, and integration
  - [x] 8.1 Create `src/ai_agent/decision_agent.py` main orchestrator
    - Implement `TradingDecisionAgent` class tying all components together
    - Implement `async run_loop()` running at configured interval (default 15 min)
    - Implement `async evaluate_once()` for single evaluation cycle
    - Implement `_check_emergency_stop()` reading state files for emergency flag
    - Implement `get_status()` returning current agent state for CLI
    - Write Decision_Output to `logs/ai_agent_decision.json`
    - Write structured log to `logs/ai_agent_log.jsonl` every cycle
    - Support advisory mode (log + Telegram only) and active mode (forward to execution)
    - Read `AI_AGENT_MODE` environment variable for mode selection
    - Implement adaptive weight adjustment based on trade journal hit rates
    - Handle 3 consecutive all-unavailable cycles (critical alert + pause)
    - Send Telegram notifications for buy/sell with confidence > 0.7
    - Send startup notification with config summary
    - Log performance warning if cycle > 30 seconds
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 8.1, 8.2, 8.3, 8.4, 8.5, 8.6_

  - [x] 8.2 Create `src/ai_agent/decision_cli.py` CLI status command
    - Implement CLI entry point at `python -m src.ai_agent.decision_cli status`
    - Print current agent state: last decision, composite score, signal availability, config summary
    - Format output for terminal readability
    - _Requirements: 7.8_

  - [x] 8.3 Update `src/ai_agent/__init__.py` to export new modules
    - Add exports for all new classes: `TradingDecisionAgent`, `SignalAggregator`, `CompositeScorer`, `DecisionGenerator`, `PositionSizer`, `TradeJournal`, `ConfigManager`
    - Add exports for models and adapters
    - _Requirements: 7.1_

- [x] 9. Integration testing and final wiring
  - [x]* 9.1 Write integration tests for end-to-end evaluation cycle
    - Test full evaluation cycle with mock signal sources
    - Test config hot-reload detection
    - Test advisory vs active mode behavior
    - Test emergency stop propagation from external state files
    - Test atomic CSV write verification
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.7_

- [x] 10. Final checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional and can be skipped for faster MVP
- Each task references specific requirements for traceability
- Checkpoints ensure incremental validation
- Property tests validate universal correctness properties from the design document using `hypothesis`
- Unit tests validate specific examples and edge cases
- The agent reads existing state files non-intrusively — zero disruption to existing strategies
- All 11 correctness properties from the design are covered by property test tasks (1.2, 2.3, 4.2, 5.2–5.5, 5.7–5.8, 7.2)
- Python 3.14 with pydantic, aiohttp, numpy, and hypothesis as dependencies

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2", "1.3"] },
    { "id": 2, "tasks": ["1.4", "2.1"] },
    { "id": 3, "tasks": ["2.2"] },
    { "id": 4, "tasks": ["2.3", "4.1"] },
    { "id": 5, "tasks": ["4.2", "5.1", "5.6"] },
    { "id": 6, "tasks": ["5.2", "5.3", "5.4", "5.5", "5.7", "5.8"] },
    { "id": 7, "tasks": ["7.1"] },
    { "id": 8, "tasks": ["7.2", "8.1"] },
    { "id": 9, "tasks": ["8.2", "8.3"] },
    { "id": 10, "tasks": ["9.1"] }
  ]
}
```
