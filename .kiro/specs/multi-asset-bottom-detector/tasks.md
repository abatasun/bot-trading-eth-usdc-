# Implementation Plan: Multi-Asset Bottom Detector

## Overview

Extend the existing single-asset ETH bottom detector to evaluate 12 cryptocurrency assets in parallel. New code is isolated in `multi.py` and `fetchers/binance_candles.py`. The only modification to existing code is parameterizing `FundingRateFetcher` with a `symbol` argument (defaulting to `"ETHUSDT"` for backward compatibility). The CLI gains a `--multi` flag for multi-asset mode.

## Tasks

- [x] 1. Create BinanceCandleFetcher
  - [x] 1.1 Implement `src/bottom_detector/fetchers/binance_candles.py`
    - Create `BinanceCandleFetcher` class with `symbol` constructor parameter
    - Implement `async fetch(session)` method that calls Binance `/api/v3/klines` with `interval=4h` and `limit=200`
    - Parse response into list of candle dicts (timestamp, open, high, low, close, volume)
    - Return `None` on non-200 status or parse failure with logged warning
    - _Requirements: 3.1, 3.2, 3.3, 3.4_

  - [ ]* 1.2 Write property test for trading pair construction
    - **Property 4: Trading Pair Construction**
    - **Validates: Requirements 3.2, 4.1**

  - [ ]* 1.3 Write unit tests for BinanceCandleFetcher
    - Test candle parsing from mock Binance klines response
    - Test non-200 response returns None
    - Test timeout handling
    - _Requirements: 3.1, 3.3, 3.4_

- [x] 2. Parameterize FundingRateFetcher
  - [x] 2.1 Add `symbol` parameter to `FundingRateFetcher.__init__`
    - Add `symbol: str = "ETHUSDT"` parameter to constructor
    - Replace hardcoded `BINANCE_SYMBOL` / `BYBIT_SYMBOL` in URL construction with `self._symbol`
    - Each instance maintains its own `_cache` (already the case — no change needed)
    - Default value preserves backward compatibility with existing single-asset code
    - _Requirements: 4.1, 4.2, 4.3, 4.4, 9.1_

  - [ ]* 2.2 Write property test for per-symbol cache isolation
    - **Property 5: Per-Symbol Cache Isolation**
    - **Validates: Requirements 4.4**

  - [ ]* 2.3 Write unit tests for parameterized FundingRateFetcher
    - Test that default symbol remains "ETHUSDT" (backward compat)
    - Test that custom symbol is used in Binance/Bybit URL construction
    - _Requirements: 4.1, 4.2, 4.3, 9.1_

- [x] 3. Checkpoint - Verify fetcher layer
  - Ensure all tests pass, ask the user if questions arise.

- [x] 4. Create MultiAssetDetector orchestrator and helpers
  - [x] 4.1 Implement `state_path_for_symbol` helper and `parse_asset_list` in `src/bottom_detector/multi.py`
    - Implement `state_path_for_symbol(symbol) -> Path` returning `logs/bottom_detector_state_{symbol.lower()}.json`
    - Implement `parse_asset_list(raw: str | None) -> list[str]` with validation logic
    - Define `DEFAULT_ASSETS` constant with the 12 default tickers
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 6.1_

  - [ ]* 4.2 Write property tests for asset list parsing
    - **Property 1: Asset List Parsing and Normalization**
    - **Validates: Requirements 1.1, 1.3**

  - [ ]* 4.3 Write property test for invalid symbol rejection
    - **Property 2: Invalid Symbol Rejection**
    - **Validates: Requirements 1.4**

  - [ ]* 4.4 Write property test for state file path construction
    - **Property 7: Per-Asset State File Path Construction**
    - **Validates: Requirements 6.1, 9.3**

  - [x] 4.5 Implement `AssetResult` dataclass and `MultiAssetDetector` class in `src/bottom_detector/multi.py`
    - Define `AssetResult` dataclass with `symbol`, `confluence_result`, `error` fields
    - Implement `MultiAssetDetector.__init__` creating per-asset `FundingRateFetcher` instances and loading states
    - Implement `evaluate_all(session)` using `asyncio.gather(return_exceptions=True)`
    - Implement `_evaluate_single(symbol, session, exchange_flows, eval_timestamp)`
    - Implement `persist_states()` with per-asset error isolation
    - Exchange flows passed only for ETH, `None` for all other assets
    - Log summary after each evaluation cycle
    - _Requirements: 1.5, 2.1, 2.2, 2.3, 2.4, 5.1, 5.2, 5.3, 6.2, 6.3, 6.4, 10.1, 10.2, 10.3, 10.4, 11.1, 11.2, 11.3, 11.4, 11.5_

  - [ ]* 4.6 Write property test for error isolation
    - **Property 3: Error Isolation Across Assets**
    - **Validates: Requirements 2.3, 10.1, 10.3**

  - [ ]* 4.7 Write property test for non-ETH exchange flow exclusion
    - **Property 6: Non-ETH Exchange Flow Exclusion**
    - **Validates: Requirements 5.2**

- [x] 5. Checkpoint - Verify orchestrator logic
  - Ensure all tests pass, ask the user if questions arise.

- [x] 6. Create MultiAssetNotifier and CLI integration
  - [x] 6.1 Implement `MultiAssetNotifier` class in `src/bottom_detector/multi.py`
    - Implement `from_env()` classmethod reading `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`
    - Implement `handle_result(symbol, result, is_buy_active, session)` with per-asset dedup
    - Implement `reset(symbol)` to clear dedup flag when score drops below exit threshold
    - Implement `_format_message(symbol, result)` with asset symbol, score, signals, and "BUY" action
    - _Requirements: 7.1, 7.2, 7.3, 7.4_

  - [ ]* 6.2 Write property test for notification message format
    - **Property 8: Notification Message Contains Required Fields**
    - **Validates: Requirements 7.1, 7.4**

  - [ ]* 6.3 Write property test for per-asset notification deduplication
    - **Property 9: Per-Asset Notification Deduplication**
    - **Validates: Requirements 7.2, 7.3**

  - [x] 6.4 Add `--multi` flag to CLI and wire multi-asset commands
    - Add `--multi` argument to `run`, `tick`, and `status` subparsers in `parse_args()`
    - Implement `_cmd_run_multi(args)` — continuous loop calling `MultiAssetDetector.evaluate_all`
    - Implement `_cmd_tick_multi(args)` — single multi-asset evaluation cycle
    - Implement `_cmd_status_multi(args)` — print status for all configured assets
    - Route to multi commands when `args.multi` is True, existing commands otherwise
    - _Requirements: 8.1, 8.2, 8.3, 8.4, 8.5, 9.1, 9.2_

  - [ ]* 6.5 Write integration tests for CLI multi-asset routing
    - Test `--multi` flag accepted on run, tick, status subcommands
    - Test that without `--multi`, existing single-asset path is used
    - Test multi-asset evaluation with mocked Binance API
    - _Requirements: 8.1, 8.2, 8.3, 8.4, 8.5, 9.1, 9.2_

- [x] 7. Final checkpoint - Full integration verification
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional and can be skipped for faster MVP
- Each task references specific requirements for traceability
- Checkpoints ensure incremental validation
- Property tests validate universal correctness properties from the design document
- Unit tests validate specific examples and edge cases
- The only modification to existing code is in `fetchers/funding_rate.py` (adding `symbol` param with default)
- All new code lives in `multi.py` and `fetchers/binance_candles.py`
- Test files: `tests/test_multi_asset_properties.py`, `tests/test_multi_asset_unit.py`, `tests/test_multi_asset_integration.py`

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "2.1", "4.1"] },
    { "id": 1, "tasks": ["1.2", "1.3", "2.2", "2.3", "4.2", "4.3", "4.4"] },
    { "id": 2, "tasks": ["4.5"] },
    { "id": 3, "tasks": ["4.6", "4.7", "6.1"] },
    { "id": 4, "tasks": ["6.2", "6.3", "6.4"] },
    { "id": 5, "tasks": ["6.5"] }
  ]
}
```
