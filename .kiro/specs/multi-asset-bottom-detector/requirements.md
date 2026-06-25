# Requirements Document

## Introduction

The Multi-Asset Bottom Detector extends the existing single-asset (ETH) Multi-Signal Bottom Detector to evaluate 12 cryptocurrency assets in parallel. Each asset is scored independently using the same confluence-based signal system (volume accumulation, multi-timeframe RSI, funding rate). Exchange flow analysis remains ETH-only. Assets are evaluated concurrently via asyncio.gather within a single aiohttp session, and individual Telegram alerts are sent per asset when thresholds are crossed. The feature is activated via a `--multi` CLI flag and configured through a single comma-separated environment variable listing target assets.

## Glossary

- **Multi_Asset_Detector**: The orchestration component that evaluates multiple assets in parallel using the existing bottom detection logic
- **Asset_List**: The comma-separated configuration value defining which assets to evaluate (e.g., ETH,BTC,SOL)
- **Asset_Evaluator**: The per-asset evaluation pipeline that fetches data and runs analyzers for a single asset
- **Funding_Rate_Fetcher**: The component that retrieves perpetual futures funding rate data from Binance/Bybit for a parameterized symbol
- **State_Store**: The component that persists and loads per-asset detector state as JSON files
- **Notifier**: The component that sends Telegram alerts with asset identification when thresholds are crossed
- **CLI**: The command-line interface entry point (`python -m src.bottom_detector_cli`)
- **Candle_Fetcher**: The component that retrieves OHLCV kline data from Binance public API
- **Confluence_Score**: The weighted average of available signal strengths for a single asset, ranging from 0.0 to 1.0

## Requirements

### Requirement 1: Asset Configuration

**User Story:** As a trader, I want to configure which assets are monitored, so that I can customize the detector to my portfolio.

#### Acceptance Criteria

1. THE Multi_Asset_Detector SHALL read the asset list from the `BOTTOM_MULTI_ASSETS` environment variable as a comma-separated string of uppercase ticker symbols.
2. WHEN `BOTTOM_MULTI_ASSETS` is not set or is empty, THE Multi_Asset_Detector SHALL default to the list: ETH, BTC, SOL, XRP, DOGE, XLM, AVAX, NEAR, SUI, HYPE, LTC, TRX.
3. THE Multi_Asset_Detector SHALL strip whitespace from each symbol in the Asset_List before processing.
4. IF a symbol in the Asset_List contains non-alphanumeric characters after stripping, THEN THE Multi_Asset_Detector SHALL reject the configuration and exit with a non-zero code and an error message identifying the invalid symbol.
5. THE Multi_Asset_Detector SHALL apply the same BottomDetectorSettings (thresholds, weights, analyzer parameters) to all assets in the Asset_List.

### Requirement 2: Parallel Asset Evaluation

**User Story:** As a trader, I want all assets evaluated concurrently, so that the detection cycle completes within a reasonable time window.

#### Acceptance Criteria

1. WHEN the `--multi` flag is provided, THE CLI SHALL evaluate all assets in the Asset_List concurrently using `asyncio.gather`.
2. THE Multi_Asset_Detector SHALL create a single `aiohttp.ClientSession` and share the session across all concurrent asset evaluations.
3. IF one asset evaluation fails with an exception, THEN THE Multi_Asset_Detector SHALL log the error for that asset and continue evaluating the remaining assets.
4. THE Multi_Asset_Detector SHALL collect results from all asset evaluations before proceeding to notification and state persistence.

### Requirement 3: Per-Asset Data Fetching (Candles)

**User Story:** As a trader, I want candle data fetched for each asset independently, so that each asset is scored on its own market data.

#### Acceptance Criteria

1. THE Candle_Fetcher SHALL retrieve 4H OHLCV data from the Binance public API endpoint `/api/v3/klines` for each asset in the Asset_List.
2. THE Candle_Fetcher SHALL construct the trading pair symbol by appending "USDT" to the asset ticker (e.g., ETH becomes ETHUSDT, BTC becomes BTCUSDT).
3. THE Candle_Fetcher SHALL request a limit of 200 candles per asset per evaluation cycle.
4. IF the Binance API returns a non-200 status code for an asset, THEN THE Candle_Fetcher SHALL log a warning and mark that asset's candle data as unavailable.

### Requirement 4: Per-Asset Funding Rate Fetching

**User Story:** As a trader, I want funding rates fetched per asset, so that each asset's funding sentiment is evaluated independently.

#### Acceptance Criteria

1. THE Funding_Rate_Fetcher SHALL accept a symbol parameter to specify which perpetual futures contract to query (e.g., "BTCUSDT", "SOLUSDT").
2. THE Funding_Rate_Fetcher SHALL retrieve funding rate data from the Binance Futures API endpoint `/fapi/v1/fundingRate` using the parameterized symbol.
3. WHEN the Bybit fallback is used, THE Funding_Rate_Fetcher SHALL query the parameterized symbol on Bybit's linear perpetual endpoint.
4. THE Funding_Rate_Fetcher SHALL maintain a separate cache per symbol with the same 8-hour TTL as the existing implementation.

### Requirement 5: Exchange Flow (ETH-Only)

**User Story:** As a trader, I want exchange flow analysis applied only to ETH, so that assets without reliable on-chain flow data are not penalized.

#### Acceptance Criteria

1. WHEN the asset being evaluated is ETH, THE Asset_Evaluator SHALL include exchange flow data in the confluence scoring.
2. WHEN the asset being evaluated is not ETH, THE Asset_Evaluator SHALL pass `None` for exchange_flows to the detector, causing the exchange flow signal to be marked unavailable and excluded from scoring.
3. THE Confluence_Score for non-ETH assets SHALL be computed using only the available signals (volume, MTF RSI, funding rate) with weights redistributed among available signals.

### Requirement 6: Per-Asset State Persistence

**User Story:** As a trader, I want each asset's detector state persisted independently, so that a restart does not lose evaluation history for any asset.

#### Acceptance Criteria

1. THE State_Store SHALL persist each asset's DetectorState to a separate file at the path `logs/bottom_detector_state_{symbol_lower}.json` (e.g., `logs/bottom_detector_state_btc.json`).
2. THE State_Store SHALL use the same atomic-write pattern (temp file + os.replace) as the existing single-asset implementation.
3. WHEN loading state for an asset, THE State_Store SHALL return None if the file is missing, contains invalid JSON, or has a version mismatch, causing the detector to start with fresh state for that asset.
4. THE Multi_Asset_Detector SHALL persist state for each asset independently after each evaluation cycle, regardless of whether other assets succeeded or failed.

### Requirement 7: Per-Asset Telegram Notifications

**User Story:** As a trader, I want to receive a separate Telegram alert for each asset that crosses the buy threshold, so that I can identify which asset triggered the signal.

#### Acceptance Criteria

1. WHEN an asset's Confluence_Score crosses above the entry threshold, THE Notifier SHALL send a Telegram message that includes the asset ticker symbol in the message body.
2. THE Notifier SHALL maintain per-asset deduplication state so that repeated notifications are suppressed while an asset remains above threshold.
3. WHEN an asset's Confluence_Score drops below the exit threshold, THE Notifier SHALL reset the deduplication flag for that asset.
4. THE Notifier SHALL format the message to include: asset symbol, Confluence_Score (3 decimal places), contributing signal names with strengths, and action "BUY".

### Requirement 8: CLI Multi-Asset Mode

**User Story:** As a trader, I want a `--multi` flag on the CLI, so that I can run multi-asset detection without affecting the existing single-asset ETH mode.

#### Acceptance Criteria

1. WHEN the `--multi` flag is provided to the `run` subcommand, THE CLI SHALL execute the multi-asset evaluation loop instead of the single-asset ETH loop.
2. WHEN the `--multi` flag is provided to the `tick` subcommand, THE CLI SHALL execute a single multi-asset evaluation cycle and exit.
3. WHEN the `--multi` flag is not provided, THE CLI SHALL execute the existing single-asset ETH detection logic unchanged.
4. THE CLI SHALL accept the `--multi` flag on both the `run` and `tick` subcommands.
5. WHEN the `--multi` flag is provided to the `status` subcommand, THE CLI SHALL print status for all configured assets.

### Requirement 9: Existing Single-Asset Compatibility

**User Story:** As a trader, I want the existing ETH-only detector to remain unchanged, so that my current setup continues to work without modification.

#### Acceptance Criteria

1. THE Multi_Asset_Detector SHALL not modify the existing single-asset ETH detection code paths.
2. THE existing state file at `logs/bottom_detector_state.json` SHALL remain used exclusively by the single-asset ETH detector.
3. THE Multi_Asset_Detector SHALL use separate state files (per Requirement 6) that do not conflict with the existing single-asset state file.

### Requirement 10: Error Isolation

**User Story:** As a trader, I want failures in one asset's evaluation to not affect other assets, so that the system remains robust across diverse market conditions.

#### Acceptance Criteria

1. IF the Candle_Fetcher fails for one asset, THEN THE Multi_Asset_Detector SHALL skip that asset's evaluation and proceed with the remaining assets.
2. IF the Funding_Rate_Fetcher fails for one asset, THEN THE Asset_Evaluator SHALL mark the funding rate signal as unavailable and compute the Confluence_Score using the remaining available signals.
3. IF state persistence fails for one asset, THEN THE Multi_Asset_Detector SHALL log the error and continue persisting state for the remaining assets.
4. THE Multi_Asset_Detector SHALL log a summary after each evaluation cycle indicating how many assets were evaluated successfully and how many failed.

### Requirement 11: Reuse of Existing Analyzers

**User Story:** As a developer, I want the multi-asset detector to reuse existing pure-function analyzers, so that scoring logic remains consistent and maintainable.

#### Acceptance Criteria

1. THE Asset_Evaluator SHALL use the existing `analyze_volume` pure function for volume signal computation.
2. THE Asset_Evaluator SHALL use the existing `analyze_mtf_rsi` pure function for multi-timeframe RSI signal computation.
3. THE Asset_Evaluator SHALL use the existing `analyze_funding_rate` pure function for funding rate signal computation.
4. THE Asset_Evaluator SHALL use the existing `compute_confluence` pure function for confluence scoring.
5. THE Multi_Asset_Detector SHALL not duplicate or fork any existing analyzer logic.
