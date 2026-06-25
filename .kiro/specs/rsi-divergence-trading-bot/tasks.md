# Implementation Plan: RSI Divergence Trading Bot

## Overview

Implement the RSI Divergence Trading Bot as a new strategy module (`src/rsi_divergence/`) following the existing `accumulator_swing` pattern. The bot detects bullish/bearish RSI divergences on 5-minute candles and executes full ETH/USDC swaps on Uniswap V3 (Base network). Implementation proceeds from core computation (detector) outward to orchestration (runner) and CLI integration.

## Tasks

- [x] 1. Set up module structure and configuration
  - [x] 1.1 Create `src/rsi_divergence/__init__.py` with module docstring and public exports
    - Create the package directory and `__init__.py`
    - Export key classes: `RsiDivSettings`, `RSIDivergenceDetector`, `DivergenceSignal`, `DetectorResult`
    - _Requirements: 15.1_

  - [x] 1.2 Implement `src/rsi_divergence/config.py` with `RsiDivSettings` pydantic-settings model
    - Define all fields with `RSI_DIV_` env prefix, defaults, and `Field(ge=..., le=...)` range constraints
    - Include `lookback_candles` computed property (lookback_days × 288)
    - Add `model_validator` for live mode requiring PRIVATE_KEY
    - Share common config (RPC_HTTP_URL, PRIVATE_KEY, TELEGRAM_*) without prefix
    - Validate all ranges: rsi_period 2–100, lookback_days 1–30, pivot_bars 1–50, slippage_bps 1–500, gas_limit_eth 0.0001–0.01
    - _Requirements: 15.1, 15.2, 15.3, 15.4, 15.5, 15.6_

- [x] 2. Implement RSI Divergence Detector (core computation)
  - [x] 2.1 Implement `RSIDivergenceDetector.compute_rsi()` in `src/rsi_divergence/detector.py`
    - Wilder smoothing RSI (alpha = 1/period) on close prices using numpy
    - Return NaN for warmup period (first 2×period candles)
    - Handle edge case: all prices identical → RSI = 100
    - Validate inputs: reject zero, negative, NaN, Infinity values
    - Require minimum 2×period (28) candles
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5_

  - [x]* 2.2 Write property test: RSI determinism (Property 1 from Req 5.1)
    - **Property 1: Determinism — same input produces bit-identical output**
    - Generate random valid OHLCV arrays (length 100–1440), run detector twice, assert identical results
    - **Validates: Requirements 5.1**

  - [x]* 2.3 Write property test: RSI output range
    - **Property: RSI values always in [0, 100] for valid inputs**
    - Generate random valid close price arrays (length ≥ 28), compute RSI, assert all non-NaN values ∈ [0, 100]
    - **Validates: Requirements 1.3**

  - [x] 2.4 Implement `RSIDivergenceDetector.find_pivot_highs()` and `find_pivot_lows()`
    - 5-bar left/right comparison (configurable via `pivot_bars`)
    - Use `>=` for highs, `<=` for lows (inclusive)
    - Only consider candidates with full context on both sides (discard edges)
    - Return list of indices into the candle array
    - _Requirements: 2.1, 2.2, 2.3, 2.5_

  - [x] 2.5 Implement `RSIDivergenceDetector.evaluate()` — divergence detection logic
    - Find price pivot highs/lows using candle high/low values
    - Find RSI pivot highs/lows using RSI values at close
    - Associate each price pivot with RSI at same candle index
    - Bullish: 2 most recent price pivot lows show lower-low AND 2 most recent RSI pivot lows show higher-low
    - Bearish: 2 most recent price pivot highs show higher-high AND 2 most recent RSI pivot highs show lower-high
    - Enforce 20-candle minimum separation between pivot pairs
    - Enforce 50-candle maximum temporal gap between price and RSI pivots
    - Signal deduplication via `last_signal_pivots` tuple comparison
    - At most one signal per evaluation (bullish XOR bearish XOR none)
    - Return `DetectorResult` with full metadata
    - _Requirements: 2.4, 2.6, 3.1, 3.2, 3.3, 3.4, 3.5, 4.1, 4.2, 4.3, 4.4, 4.5, 4.6_

  - [x]* 2.6 Write property test: Mutual exclusion (Property 2 from Req 5.2)
    - **Property 2: At most one signal type per evaluation**
    - Generate random valid OHLCV arrays, run evaluate(), assert signal is bullish OR bearish OR None — never both
    - **Validates: Requirements 5.2**

  - [x]* 2.7 Write property test: Self-consistency (Properties 3 & 4 from Req 5.3, 5.4)
    - **Property 3: Bullish signal metadata satisfies lower-low price AND higher-low RSI**
    - **Property 4: Bearish signal metadata satisfies higher-high price AND lower-high RSI**
    - When signal is emitted, verify reported pivot values satisfy the divergence condition
    - **Validates: Requirements 5.3, 5.4**

- [x] 3. Checkpoint - Ensure detector tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 4. Implement State Store
  - [x] 4.1 Implement `src/rsi_divergence/state_store.py`
    - Define `RsiDivState` dataclass with fields: position, last_signal_ts, last_signal_pivots, last_trade_action, last_trade_price, last_trade_amount, last_swap_ts, updated_at
    - Implement `save_state()` with atomic write (tempfile + os.replace)
    - Implement `load_state()` with version check, JSON parse, corruption recovery
    - On corrupt/missing file: return None (caller infers position from wallet)
    - Log warning if gap > 10 minutes since last update
    - _Requirements: 10.1, 10.2, 10.3, 10.4, 10.5_

  - [x]* 4.2 Write unit tests for state store
    - Test atomic write (verify temp file cleanup on error)
    - Test load with valid JSON, corrupt JSON, missing file, wrong version
    - Test gap detection warning
    - _Requirements: 10.1, 10.2, 10.3, 10.4, 10.5_

- [x] 5. Extend OHLCV Fetcher with 5-minute support
  - [x] 5.1 Add paginated Binance 5m fetch to `src/data/ohlcv.py`
    - Add `fetch_binance_5m()` function that fetches 1468+ candles via 2 paginated requests (Binance max 1000/request)
    - Use `startTime`/`endTime` params for pagination
    - Validate candles: discard where open/high/low/close <= 0 or high < low
    - Reject dataset if fewer than 1468 valid candles remain after validation
    - Add fallback chain: Binance → GeckoTerminal → DexScreener
    - Extend `OHLCVClient` with `get_5m(limit=1468)` method
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5_

- [x] 6. Implement Swap Executor wrapper
  - [x] 6.1 Implement `src/rsi_divergence/executor.py` with `DivergenceSwapExecutor`
    - Wrap existing `UniswapV3Executor` for full-balance swaps
    - `swap_all_usdc_to_eth()`: swap entire USDC balance
    - `swap_all_eth_to_usdc()`: swap ETH balance minus gas reserve (0.005 ETH)
    - Gas cost check: skip if estimated gas > 0.0005 ETH
    - QuoterV2 for expected output; fallback to slot0() spot price if QuoterV2 reverts
    - Apply 50 bps slippage tolerance, 120s deadline
    - Token approval check before swap (approve max uint256 if needed)
    - Retry logic: 3 attempts with exponential backoff (5s, 15s, 45s)
    - Paper mode: use `PaperBroker` with 0.3% fee + 0.5% slippage
    - Return `SwapResult` dataclass
    - _Requirements: 8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 8.7, 8.8, 8.9, 9.1, 9.2_

- [x] 7. Implement Runner (trading loop orchestration)
  - [x] 7.1 Implement `src/rsi_divergence/runner.py` with `tick()` and `run_loop()`
    - `tick()`: single evaluation cycle — fetch candles, evaluate detector, execute swap if signal, persist state, send notification
    - `run_loop()`: continuous loop aligned to 5-minute UTC boundaries (sleep until :00, :05, :10... + 5 seconds)
    - Cooldown enforcement: 30 minutes (6 cycles) between swaps
    - Pending transaction check: skip evaluation if swap pending
    - Position check: skip swap if already positioned correctly
    - Balance thresholds: USDC > 1 for buy, ETH > gas_reserve + 0.0001 for sell
    - Logging: INFO per cycle (timestamp, RSI, pivots, signal, action), DEBUG for full indicator snapshot
    - Trade history CSV append (create with header if missing)
    - Paper trade CSV append
    - Error handling: log + Telegram on persistent failures (3+ consecutive)
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 7.8, 7.9, 9.3, 12.1, 12.2, 12.3, 12.4_

  - [x]* 7.2 Write unit tests for runner tick logic
    - Mock OHLCVClient and executor
    - Test: bullish signal + USDC balance → buy executed
    - Test: bearish signal + ETH balance → sell executed
    - Test: signal during cooldown → suppressed
    - Test: already positioned → no action
    - _Requirements: 7.2, 7.3, 7.4, 7.5, 7.9_

- [x] 8. Checkpoint - Ensure core modules integrate correctly
  - Ensure all tests pass, ask the user if questions arise.

- [x] 9. Implement CLI integration
  - [x] 9.1 Implement `src/rsi_divergence_cli.py` with argparse subcommands
    - Subcommands: `paper run`, `live run [--yes]`, `paper tick`, `status`, `backtest`
    - `run`: continuous loop with SIGINT handler (persist state on Ctrl+C, exit 0)
    - `live run`: require `--yes` flag or interactive confirmation
    - `tick`: single cycle, persist state, exit 0 on success / non-zero on failure
    - `status`: display mode, last update, position, last signal, balances
    - Handle missing state file gracefully (report "no state found", exit 0)
    - _Requirements: 13.1, 13.2, 13.3, 13.4, 13.5, 13.6, 13.7, 9.4, 9.5, 9.6_

- [x] 10. Implement Backtest module
  - [x] 10.1 Implement `src/rsi_divergence/backtest.py`
    - `BacktestConfig` dataclass with defaults: lookback=1440, rsi_period=14, pivot_bars=5, fee=0.3%, slippage=0.5%, initial_usdc=10000, cooldown=6 candles
    - `run_backtest()`: simulate divergence strategy on historical candles
    - Apply same entry/exit logic as live (detector + cooldown + full swap)
    - Apply 0.3% fee + 0.5% slippage per swap
    - Calculate metrics: total_trades, win_rate, total_return_pct, max_drawdown_pct, profit_factor, sharpe_ratio
    - Validate minimum 200 candles after warmup
    - CLI argument validation with range checks
    - Data source: `--data-file` CSV or `--start-date`/`--end-date` fetch
    - Print formatted summary table to stdout
    - _Requirements: 14.1, 14.2, 14.3, 14.4, 14.5, 14.6, 14.7, 14.8_

  - [x]* 10.2 Write unit tests for backtest module
    - Test with known dataset producing expected number of trades
    - Test metrics calculation (win rate, drawdown, profit factor)
    - Test insufficient data rejection
    - Test CLI argument validation
    - _Requirements: 14.2, 14.5, 14.7_

- [x] 11. Implement Telegram notifications integration
  - [x] 11.1 Add Telegram notification calls to runner
    - Notify on trade execution: signal type, direction, amount, price, balances
    - Notify on bot start/stop with mode
    - Notify on persistent error (3+ consecutive failures), throttled to 1 per 15 minutes, truncated to 500 chars
    - Graceful degradation: if credentials missing, log warning and operate without notifications
    - On send failure: log and continue (no retry)
    - _Requirements: 11.1, 11.2, 11.3, 11.4, 11.5_

- [x] 12. Final checkpoint - Full integration verification
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional and can be skipped for faster MVP
- Each task references specific requirements for traceability
- Checkpoints ensure incremental validation
- Property tests validate universal correctness properties from Requirement 5
- Unit tests validate specific examples and edge cases
- The implementation uses Python with numpy, pydantic-settings, asyncio, and web3.py
- Follow existing `accumulator_swing` patterns for runner/state_store/CLI structure

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.2"] },
    { "id": 1, "tasks": ["2.1", "4.1"] },
    { "id": 2, "tasks": ["2.2", "2.3", "2.4", "4.2", "5.1"] },
    { "id": 3, "tasks": ["2.5"] },
    { "id": 4, "tasks": ["2.6", "2.7", "6.1"] },
    { "id": 5, "tasks": ["7.1"] },
    { "id": 6, "tasks": ["7.2", "9.1", "10.1", "11.1"] },
    { "id": 7, "tasks": ["10.2"] }
  ]
}
```
