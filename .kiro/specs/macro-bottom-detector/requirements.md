# Requirements Document

## Introduction

The Macro Bottom Detector is a separate module that identifies macro-scale market bottoms across 11 cryptocurrency assets (ETH, BTC, SOL, XRP, DOGE, XLM, AVAX, NEAR, SUI, LTC, TRX) using daily and weekly timeframe signals. Unlike the existing 4H bottom detector which focuses on short-term confluence, this module evaluates long-term macro indicators — MA200 distance, weekly RSI extremes, volatility compression, long-term funding rate trends, and all-time-high drawdown — once per day. A weighted confluence score determines whether a macro bottom alert is warranted, with a 30-day cooldown per asset to prevent alert fatigue.

## Glossary

- **Macro_Detector**: The macro bottom detection module located at `src/macro_bottom_detector/`
- **Signal_Analyzer**: A pure-function component that computes a signal strength from market data
- **Confluence_Scorer**: The component that combines weighted signal strengths into a single score
- **MA200_Signal**: Signal measuring the distance of current price below the 200-day moving average
- **Weekly_RSI_Signal**: Signal detecting extreme oversold conditions on the weekly RSI
- **Volatility_Compression_Signal**: Signal detecting historically low volatility preceding a move
- **Funding_Trend_Signal**: Signal measuring sustained negative funding rates over an extended period
- **ATH_Drawdown_Signal**: Signal measuring the percentage drawdown from all-time high
- **Macro_Config**: Pydantic-settings configuration class with `MACRO_` environment variable prefix
- **State_Store**: Per-asset JSON state persistence at `logs/macro_bottom_state_{symbol}.json`
- **Alert_Cooldown**: 30-day period after an alert during which no new alert is sent for the same asset
- **BinanceCandleFetcher**: Existing fetcher class extended to support daily and weekly intervals
- **FundingRateFetcher**: Existing fetcher class extended to retrieve longer funding rate history
- **MultiAssetNotifier**: Existing Telegram notification pattern reused for macro alerts
- **CLI_Interface**: Command-line interface accessed via `--macro` flag on tick/run/status subcommands

## Requirements

### Requirement 1: Asset Configuration

**User Story:** As a trader, I want to configure which assets are monitored for macro bottoms, so that I can focus on the cryptocurrencies I care about.

#### Acceptance Criteria

1.1 THE Macro_Config SHALL define a default asset list containing ETH, BTC, SOL, XRP, DOGE, XLM, AVAX, NEAR, SUI, LTC, and TRX.

1.2 WHEN the `MACRO_ASSETS` environment variable is set, THE Macro_Config SHALL parse the comma-separated value into a list of uppercase asset symbols.

1.3 THE Macro_Config SHALL validate that each asset symbol contains only alphanumeric characters.

1.4 IF an asset symbol contains non-alphanumeric characters, THEN THE Macro_Detector SHALL exit with a non-zero code and an error message identifying the invalid symbol.

### Requirement 2: Data Fetching — Daily Candles

**User Story:** As a trader, I want the system to fetch 200 daily candles per asset, so that macro indicators have sufficient historical data.

#### Acceptance Criteria

2.1 WHEN a daily evaluation is triggered, THE BinanceCandleFetcher SHALL request 200 daily candles from the Binance `/api/v3/klines` endpoint with `interval=1d` for each configured asset.

2.2 THE BinanceCandleFetcher SHALL construct the trading pair by appending "USDT" to the asset symbol.

2.3 THE BinanceCandleFetcher SHALL parse each kline into a candle dict containing timestamp, open, high, low, close, and volume fields.

2.4 IF the Binance API returns a non-200 status code, THEN THE BinanceCandleFetcher SHALL log a warning and return None for that asset.

2.5 IF the Binance API request exceeds 15 seconds, THEN THE BinanceCandleFetcher SHALL abort the request and return None for that asset.

### Requirement 3: Data Fetching — Weekly Candles

**User Story:** As a trader, I want the system to fetch 52 weekly candles per asset, so that weekly RSI can be computed accurately.

#### Acceptance Criteria

3.1 WHEN a daily evaluation is triggered, THE BinanceCandleFetcher SHALL request 52 weekly candles from the Binance `/api/v3/klines` endpoint with `interval=1w` for each configured asset.

3.2 THE BinanceCandleFetcher SHALL parse weekly klines using the same candle dict format as daily candles.

3.3 IF the weekly candle fetch fails, THEN THE Macro_Detector SHALL mark the Weekly_RSI_Signal as unavailable for that asset and proceed with remaining signals.

### Requirement 4: Data Fetching — Funding Rate History

**User Story:** As a trader, I want the system to fetch extended funding rate history, so that long-term funding trends can be detected.

#### Acceptance Criteria

4.1 WHEN a daily evaluation is triggered, THE FundingRateFetcher SHALL request funding rate history with a limit sufficient to cover 30 days of 8-hourly entries (minimum 90 entries) for each configured asset.

4.2 THE FundingRateFetcher SHALL construct the futures pair by appending "USDT" to the asset symbol.

4.3 IF the funding rate fetch fails for an asset, THEN THE Macro_Detector SHALL mark the Funding_Trend_Signal as unavailable for that asset and proceed with remaining signals.

### Requirement 5: MA200 Distance Signal

**User Story:** As a trader, I want to detect when price is significantly below the 200-day moving average, so that I can identify macro oversold conditions.

#### Acceptance Criteria

5.1 THE Signal_Analyzer SHALL compute the 200-day simple moving average from the 200 daily candle close prices.

5.2 THE Signal_Analyzer SHALL compute the MA200 distance as `(close - MA200) / MA200`.

5.3 WHEN the current close price is at or above the MA200, THE Signal_Analyzer SHALL return a strength of 0.0 for the MA200_Signal.

5.4 WHEN the current close price is below the MA200, THE Signal_Analyzer SHALL compute strength as `min(1.0, abs(distance) / MACRO_MA200_MAX_DISTANCE)` where MACRO_MA200_MAX_DISTANCE is configurable and defaults to 0.40.

5.5 IF fewer than 200 daily candles are available, THEN THE Signal_Analyzer SHALL mark the MA200_Signal as unavailable.

### Requirement 6: Weekly RSI Extreme Signal

**User Story:** As a trader, I want to detect extreme weekly RSI oversold conditions, so that I can identify historically rare buying opportunities.

#### Acceptance Criteria

6.1 THE Signal_Analyzer SHALL compute the 14-period RSI from the 52 weekly candle close prices.

6.2 WHEN the weekly RSI is at or above MACRO_WEEKLY_RSI_THRESHOLD (configurable, default 30), THE Signal_Analyzer SHALL return a strength of 0.0 for the Weekly_RSI_Signal.

6.3 WHEN the weekly RSI is below MACRO_WEEKLY_RSI_THRESHOLD, THE Signal_Analyzer SHALL compute strength as `min(1.0, (MACRO_WEEKLY_RSI_THRESHOLD - rsi) / (MACRO_WEEKLY_RSI_THRESHOLD - MACRO_WEEKLY_RSI_EXTREME))` where MACRO_WEEKLY_RSI_EXTREME is configurable and defaults to 15.

6.4 IF fewer than 16 weekly candles are available (14 for RSI period plus 2 for initial values), THEN THE Signal_Analyzer SHALL mark the Weekly_RSI_Signal as unavailable.

### Requirement 7: Volatility Compression Signal

**User Story:** As a trader, I want to detect periods of historically low volatility, so that I can identify potential breakout setups from macro bottoms.

#### Acceptance Criteria

7.1 THE Signal_Analyzer SHALL compute the 30-day rolling standard deviation of daily log returns from the daily candle close prices.

7.2 THE Signal_Analyzer SHALL compute the percentile rank of the current 30-day volatility relative to the full 200-day history of 30-day rolling volatilities.

7.3 WHEN the volatility percentile is at or above MACRO_VOL_PERCENTILE_THRESHOLD (configurable, default 0.20), THE Signal_Analyzer SHALL return a strength of 0.0 for the Volatility_Compression_Signal.

7.4 WHEN the volatility percentile is below MACRO_VOL_PERCENTILE_THRESHOLD, THE Signal_Analyzer SHALL compute strength as `min(1.0, (MACRO_VOL_PERCENTILE_THRESHOLD - percentile) / MACRO_VOL_PERCENTILE_THRESHOLD)`.

7.5 IF fewer than 60 daily candles are available (30 for the rolling window plus 30 for meaningful percentile ranking), THEN THE Signal_Analyzer SHALL mark the Volatility_Compression_Signal as unavailable.

### Requirement 8: Long-Term Funding Trend Signal

**User Story:** As a trader, I want to detect sustained negative funding rates over weeks, so that I can identify prolonged bearish sentiment that precedes macro bottoms.

#### Acceptance Criteria

8.1 THE Signal_Analyzer SHALL compute the average funding rate over the most recent 30 days of funding rate entries.

8.2 WHEN the 30-day average funding rate is at or above MACRO_FUNDING_THRESHOLD (configurable, default -0.0001), THE Signal_Analyzer SHALL return a strength of 0.0 for the Funding_Trend_Signal.

8.3 WHEN the 30-day average funding rate is below MACRO_FUNDING_THRESHOLD, THE Signal_Analyzer SHALL compute strength as `min(1.0, (MACRO_FUNDING_THRESHOLD - avg_rate) / (MACRO_FUNDING_THRESHOLD - MACRO_FUNDING_EXTREME))` where MACRO_FUNDING_EXTREME is configurable and defaults to -0.001.

8.4 IF fewer than 30 days of funding rate data are available, THEN THE Signal_Analyzer SHALL mark the Funding_Trend_Signal as unavailable.

### Requirement 9: ATH Drawdown Signal

**User Story:** As a trader, I want to detect large drawdowns from all-time high, so that I can identify assets trading at historically discounted levels.

#### Acceptance Criteria

9.1 THE Signal_Analyzer SHALL determine the all-time high from the maximum high price across all 200 daily candles.

9.2 THE Signal_Analyzer SHALL compute the drawdown as `(ATH - close) / ATH`.

9.3 WHEN the drawdown is at or below MACRO_ATH_DRAWDOWN_MIN (configurable, default 0.50), THE Signal_Analyzer SHALL return a strength of 0.0 for the ATH_Drawdown_Signal.

9.4 WHEN the drawdown exceeds MACRO_ATH_DRAWDOWN_MIN, THE Signal_Analyzer SHALL compute strength as `min(1.0, (drawdown - MACRO_ATH_DRAWDOWN_MIN) / (MACRO_ATH_DRAWDOWN_MAX - MACRO_ATH_DRAWDOWN_MIN))` where MACRO_ATH_DRAWDOWN_MAX is configurable and defaults to 0.85.

9.5 IF fewer than 200 daily candles are available, THEN THE Signal_Analyzer SHALL use the maximum high from available candles as the ATH proxy.

### Requirement 10: Weighted Confluence Scoring

**User Story:** As a trader, I want signals combined into a single score using configurable weights, so that I can tune the relative importance of each macro indicator.

#### Acceptance Criteria

10.1 THE Confluence_Scorer SHALL compute the macro confluence score as the weighted average of available signal strengths, where weights are normalized to sum to 1.0 across available signals only.

10.2 THE Macro_Config SHALL define configurable weights for each signal: MACRO_WEIGHT_MA200 (default 0.25), MACRO_WEIGHT_WEEKLY_RSI (default 0.25), MACRO_WEIGHT_VOLATILITY (default 0.15), MACRO_WEIGHT_FUNDING (default 0.15), MACRO_WEIGHT_ATH_DRAWDOWN (default 0.20).

10.3 THE Confluence_Scorer SHALL produce a score in the range [0.0, 1.0] inclusive for all valid inputs.

10.4 WHEN all signal strengths are 0.0, THE Confluence_Scorer SHALL produce a score of exactly 0.0.

10.5 WHEN all signal strengths are 1.0, THE Confluence_Scorer SHALL produce a score of exactly 1.0.

10.6 WHEN no signals are available, THE Confluence_Scorer SHALL produce a score of 0.0 with status "no_data".

10.7 THE Macro_Config SHALL validate that all weights are non-negative and at least one weight is greater than zero.

### Requirement 11: Confluence Threshold

**User Story:** As a trader, I want a configurable threshold that determines when a macro bottom alert fires, so that I can control alert sensitivity.

#### Acceptance Criteria

11.1 WHEN the macro confluence score meets or exceeds MACRO_CONFLUENCE_THRESHOLD (configurable, default 0.60), THE Macro_Detector SHALL mark the asset as in a macro bottom state.

11.2 THE Macro_Config SHALL validate that MACRO_CONFLUENCE_THRESHOLD is between 0.1 and 0.95 inclusive.

### Requirement 12: Evaluation Cadence

**User Story:** As a trader, I want macro evaluation to run once per day, so that the system operates on the appropriate timeframe for macro signals without excessive API calls.

#### Acceptance Criteria

12.1 WHEN the `run` subcommand is active with `--macro` flag, THE Macro_Detector SHALL evaluate all configured assets once per UTC day at 00:00 UTC.

12.2 WHEN the `tick` subcommand is invoked with `--macro` flag, THE Macro_Detector SHALL perform a single evaluation cycle for all configured assets and exit.

12.3 THE Macro_Detector SHALL persist the last evaluation timestamp in each asset's state file.

### Requirement 13: Alert Cooldown

**User Story:** As a trader, I want a 30-day cooldown per asset after an alert fires, so that I am not overwhelmed with repeated alerts during prolonged bottom conditions.

#### Acceptance Criteria

13.1 WHEN a macro bottom alert is sent for an asset, THE State_Store SHALL record the alert timestamp for that asset.

13.2 WHILE an asset is within 30 days of its last alert timestamp, THE Macro_Detector SHALL suppress new alerts for that asset.

13.3 WHEN 30 days have elapsed since the last alert for an asset, THE Macro_Detector SHALL allow a new alert to be sent if the confluence threshold is met.

### Requirement 14: Per-Asset State Persistence

**User Story:** As a trader, I want each asset's macro state persisted independently, so that a restart does not lose evaluation history.

#### Acceptance Criteria

14.1 THE State_Store SHALL persist state for each asset to `logs/macro_bottom_state_{symbol_lower}.json`.

14.2 THE State_Store SHALL include the last evaluation timestamp, confluence score, signal availability, and last alert timestamp in the persisted state.

14.3 IF a state file is missing or contains invalid JSON, THEN THE Macro_Detector SHALL start with a fresh state for that asset.

14.4 THE State_Store SHALL write state atomically using a temp-file-then-replace pattern.

14.5 IF a state write fails for one asset, THEN THE Macro_Detector SHALL log a warning and continue persisting state for other assets.

### Requirement 15: Configuration

**User Story:** As a trader, I want all macro detector parameters configurable via environment variables, so that I can tune behavior without code changes.

#### Acceptance Criteria

15.1 THE Macro_Config SHALL use pydantic-settings with the `MACRO_` environment variable prefix.

15.2 THE Macro_Config SHALL read values from the `.env` file as defaults, with actual environment variables taking precedence.

15.3 IF a configuration value is outside its valid range, THEN THE Macro_Config SHALL raise a validation error at startup with a message identifying the variable and constraint.

15.4 IF MACRO_CONFLUENCE_THRESHOLD is not between 0.1 and 0.95, THEN THE Macro_Config SHALL raise a validation error.

### Requirement 16: CLI Integration

**User Story:** As a trader, I want to access macro bottom detection via the existing CLI with a `--macro` flag, so that I can run, tick, and check status using familiar commands.

#### Acceptance Criteria

16.1 WHEN the `--macro` flag is provided with the `tick` subcommand, THE CLI_Interface SHALL invoke the Macro_Detector single evaluation cycle.

16.2 WHEN the `--macro` flag is provided with the `run` subcommand, THE CLI_Interface SHALL invoke the Macro_Detector continuous daily loop.

16.3 WHEN the `--macro` flag is provided with the `status` subcommand, THE CLI_Interface SHALL display the macro state for all configured assets in a table format.

16.4 THE CLI_Interface SHALL display each asset's symbol, macro confluence score, last alert date, and cooldown status in the status output.

### Requirement 17: Telegram Notifications

**User Story:** As a trader, I want to receive Telegram alerts when a macro bottom is detected, so that I am notified of rare macro buying opportunities.

#### Acceptance Criteria

17.1 WHEN a macro bottom alert fires for an asset (score meets threshold and cooldown has elapsed), THE MultiAssetNotifier SHALL send a Telegram message containing the asset symbol, macro confluence score, and contributing signal strengths.

17.2 IF Telegram credentials are not configured, THEN THE Macro_Detector SHALL log a warning at startup and operate without notifications.

17.3 IF a Telegram send fails, THEN THE Macro_Detector SHALL log a warning and continue normal operation without retry.

17.4 THE MultiAssetNotifier SHALL format the macro alert message distinctly from existing 4H bottom detector alerts.

### Requirement 18: Module Isolation

**User Story:** As a developer, I want the macro bottom detector in a separate module, so that it does not interfere with the existing 4H bottom detector.

#### Acceptance Criteria

18.1 THE Macro_Detector SHALL reside in the `src/macro_bottom_detector/` directory as a separate Python package.

18.2 THE Macro_Detector SHALL reuse the existing BinanceCandleFetcher class by extending it to support daily and weekly intervals.

18.3 THE Macro_Detector SHALL reuse the existing FundingRateFetcher class by requesting longer history via the limit parameter.

18.4 THE Macro_Detector SHALL not modify any existing `src/bottom_detector/` module files.

### Requirement 19: Data Source

**User Story:** As a trader, I want all data sourced from Binance public API, so that no API key is required for macro detection.

#### Acceptance Criteria

19.1 THE Macro_Detector SHALL fetch all candle data from the Binance public spot API (`/api/v3/klines`) which requires no authentication.

19.2 THE Macro_Detector SHALL fetch all funding rate data from the Binance public futures API (`/fapi/v1/fundingRate`) which requires no authentication.

### Requirement 20: Error Isolation

**User Story:** As a trader, I want failures in one asset's evaluation to not affect other assets, so that the system remains robust.

#### Acceptance Criteria

20.1 IF data fetching fails for one asset, THEN THE Macro_Detector SHALL log a warning and continue evaluating remaining assets.

20.2 IF a signal computation fails for one asset, THEN THE Macro_Detector SHALL mark that signal as unavailable and compute the confluence score from remaining available signals.

20.3 THE Macro_Detector SHALL log a summary after each evaluation cycle showing the count of successful and failed asset evaluations.
