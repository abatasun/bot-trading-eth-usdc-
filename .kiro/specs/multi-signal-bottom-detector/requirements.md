# Requirements Document

## Introduction

This feature adds a Multi-Signal Bottom Detector to the existing ETH/USDC Base trading bot. The detector combines multiple independent market signals — volume accumulation patterns, multi-timeframe RSI divergence confluence, extreme funding rates, and exchange outflow data — into a unified confluence scoring system. When the confluence score exceeds a configurable threshold, the detector triggers buy actions through the existing accumulator_swing policy. Unlike the single-signal approaches already in the project (RSI divergence on 5m candles, swing policy on 1H RSI thresholds), this system aims to increase bottom-detection probability by requiring agreement across orthogonal signal types before committing capital.

## Glossary

- **Bottom_Detector**: The main orchestrator module that collects signals from all sub-analyzers, computes the confluence score, and emits buy recommendations.
- **Volume_Analyzer**: The sub-module responsible for detecting accumulation volume patterns (high volume at depressed prices relative to recent history).
- **MTF_RSI_Analyzer**: The sub-module responsible for detecting RSI divergence confluence across 4-hour, daily, and weekly timeframes simultaneously.
- **Funding_Rate_Analyzer**: The sub-module responsible for detecting extreme negative funding rates on perpetual futures as a contrarian bottom signal.
- **Exchange_Flow_Analyzer**: The sub-module responsible for detecting net exchange outflows (coins leaving exchanges) as an accumulation signal.
- **Confluence_Scorer**: The pure-function module that combines weighted signal scores into a single bottom probability value between 0.0 and 1.0.
- **Signal_Result**: A standardized data structure returned by each sub-analyzer containing: signal strength (0.0–1.0), confidence level, timestamp, and metadata.
- **Confluence_Score**: A weighted sum of all active signal strengths, normalized to the range 0.0–1.0, representing the estimated probability that a market bottom is forming.
- **Accumulation_Volume**: A pattern where trading volume exceeds a threshold multiple of its moving average while price is in the lower percentile of its recent range.
- **MTF_Confluence**: A condition where RSI bullish divergence is detected on at least 2 of 3 monitored timeframes (4H, 1D, 1W) within a configurable time window.
- **Swing_Policy_Integration**: The interface through which the Bottom_Detector communicates buy recommendations to the existing `accumulator_swing` policy module.

## Requirements

### Requirement 1: Volume Accumulation Analysis

**User Story:** As a trader, I want the bot to detect high-volume accumulation at depressed prices, so that I can identify when smart money is buying during fear.

#### Acceptance Criteria

1. WHEN the current bar volume exceeds the 20-period volume moving average by a configurable multiplier (default 2.0x, valid range: 1.0 to 10.0), AND the current close price is in the lower 25th percentile of the 100-period price range, THE Volume_Analyzer SHALL emit a Signal_Result containing signal strength, the volume ratio, the price percentile, and a status indicating accumulation detected.
2. THE Volume_Analyzer SHALL compute signal strength as `min(1.0, (volume_ratio - threshold) / (max_ratio - threshold))` where volume_ratio is current volume divided by the 20-period volume MA, threshold is the configurable minimum multiplier (default 2.0x, valid range: 1.0 to 10.0), and max_ratio is the configurable saturation point (default 5.0x, valid range: must be greater than threshold, maximum 20.0). The resulting signal strength SHALL be in the range 0.0 to 1.0 inclusive.
3. IF the input candle array contains fewer than 100 bars, THEN THE Volume_Analyzer SHALL return a Signal_Result with signal strength 0.0 and status indicating insufficient data.
4. THE Volume_Analyzer SHALL compute the price percentile using the formula `(close - low_100) / (high_100 - low_100)` where low_100 and high_100 are the minimum low and maximum high over the last 100 bars respectively.
5. IF the 100-period price range is zero (high_100 equals low_100), THEN THE Volume_Analyzer SHALL return a Signal_Result with signal strength 0.0 and status indicating flat market.
6. THE Volume_Analyzer SHALL accept candle data from any timeframe (1H, 4H, 1D) and operate identically regardless of timeframe, using the bar count parameters without timeframe-specific logic.
7. IF any candle in the input array contains a non-positive close price, a non-positive high price, a non-positive low price, or a negative volume value, THEN THE Volume_Analyzer SHALL return a Signal_Result with signal strength 0.0 and status indicating invalid input data.
8. IF the configured max_ratio is less than or equal to the configured threshold, THEN THE Volume_Analyzer SHALL reject the configuration and return a Signal_Result with signal strength 0.0 and status indicating invalid configuration.

### Requirement 2: Multi-Timeframe RSI Divergence Confluence

**User Story:** As a trader, I want the bot to detect RSI bullish divergence across multiple timeframes simultaneously, so that I can identify high-conviction bottoms where multiple timeframes agree.

#### Acceptance Criteria

1. THE MTF_RSI_Analyzer SHALL evaluate RSI bullish divergence independently on three timeframes: 4-hour, daily, and weekly candles, using the same pivot-based divergence detection logic as the existing RSI_Divergence_Detector (5-bar pivot comparison, price lower-low with RSI higher-low).
2. WHEN RSI bullish divergence is detected on at least 2 of the 3 monitored timeframes within a configurable alignment window (default 3 calendar days, meaning the most recent divergence pivot timestamp on each confirming timeframe must fall within 3 days of the evaluation timestamp), THE MTF_RSI_Analyzer SHALL emit a Signal_Result with signal strength based on the number of confirming timeframes: 2 timeframes = 0.6, 3 timeframes = 1.0.
3. WHEN RSI bullish divergence is detected on only 1 timeframe within the alignment window, THE MTF_RSI_Analyzer SHALL emit a Signal_Result with signal strength 0.3 to indicate a weak but present signal.
4. IF any timeframe has insufficient candle data for divergence evaluation (fewer than 50 bars for 4H, 30 bars for daily, 20 bars for weekly), THEN THE MTF_RSI_Analyzer SHALL exclude that timeframe from the confluence count and note the exclusion in the Signal_Result metadata.
5. THE MTF_RSI_Analyzer SHALL use RSI period 14 for all timeframes and pivot detection bars of 5 for 4H, 3 for daily, and 2 for weekly.
6. THE MTF_RSI_Analyzer SHALL resample lower-timeframe candles to higher timeframes internally (4H candles to daily and weekly) when only 4H data is provided, using UTC day boundaries for daily and Monday-start boundaries for weekly.
7. FOR ALL valid candle arrays (where valid means: each bar has open, high, low, close > 0; high >= low; volume >= 0; and the array contains at least 50 bars), running the MTF_RSI_Analyzer twice on the same input SHALL produce identical Signal_Result values (determinism property).
8. IF no timeframe detects RSI bullish divergence within the alignment window, THEN THE MTF_RSI_Analyzer SHALL emit a Signal_Result with signal strength 0.0 and status indicating no divergence detected.
9. IF all 3 timeframes are excluded due to insufficient candle data, THEN THE MTF_RSI_Analyzer SHALL emit a Signal_Result with signal strength 0.0 and status indicating insufficient data across all timeframes.
10. WHEN a Signal_Result is emitted with signal strength greater than 0.0, THE MTF_RSI_Analyzer SHALL include in the Signal_Result metadata: the list of confirming timeframe names, the divergence pivot timestamps for each confirming timeframe, and the list of excluded timeframes (if any).

### Requirement 3: Funding Rate Extreme Detection

**User Story:** As a trader, I want the bot to detect extremely negative perpetual futures funding rates, so that I can identify capitulation events where shorts are paying longs at extreme levels.

#### Acceptance Criteria

1. WHEN the most recent funding rate entry (by timestamp) in the input list is below a configurable threshold (default -0.01%, i.e., -1 basis point per 8 hours), THE Funding_Rate_Analyzer SHALL emit a Signal_Result with signal strength computed per criterion 2.
2. THE Funding_Rate_Analyzer SHALL compute signal strength as `min(1.0, (threshold - funding_rate) / (threshold - extreme_rate))` where threshold is the configurable trigger level (default -0.01%) and extreme_rate is the configurable saturation level (default -0.1%).
3. WHEN the input list contains at least 3 consecutive funding rate entries with timestamps spaced no more than 9 hours apart, each with a negative rate value, and the most recent of these entries is the current (most recent by timestamp) entry, THE Funding_Rate_Analyzer SHALL apply a 1.5x multiplier to the signal strength, capped at 1.0.
4. IF the input list is empty, OR the most recent entry's timestamp is older than 9 hours relative to the evaluation timestamp provided as a parameter, THEN THE Funding_Rate_Analyzer SHALL return a Signal_Result with signal strength 0.0 and status indicating data unavailable.
5. THE Funding_Rate_Analyzer SHALL accept funding rate data as a list of timestamped rate values and an evaluation timestamp, and operate as a pure function without performing network I/O.
6. IF the most recent funding rate entry is at or above the configurable threshold, THEN THE Funding_Rate_Analyzer SHALL return a Signal_Result with signal strength 0.0 and status indicating no extreme detected.

### Requirement 4: Exchange Outflow Detection

**User Story:** As a trader, I want the bot to detect significant net outflows of ETH from exchanges, so that I can identify accumulation by long-term holders moving coins to cold storage.

#### Acceptance Criteria

1. WHEN the net exchange flow (sum of all net-flow values with timestamps within the most recent 24-hour UTC window from the input data) is negative AND the absolute value of that negative net flow exceeds a configurable threshold (default 10,000 ETH), THE Exchange_Flow_Analyzer SHALL emit a Signal_Result containing: signal strength (float 0.0 to 1.0), signal type identifier, the computed net outflow value, and a status field indicating success.
2. THE Exchange_Flow_Analyzer SHALL compute signal strength as `min(1.0, (net_outflow - threshold) / (max_outflow - threshold))` where net_outflow is the absolute value of negative net flow, threshold is the minimum trigger (default 10,000 ETH), and max_outflow is the saturation point (default 50,000 ETH), producing a value in the range 0.0 to 1.0 inclusive.
3. WHEN the net flow has been negative for each of the 3 or more most recent consecutive UTC calendar days (midnight-to-midnight UTC boundaries) present in the input data, THE Exchange_Flow_Analyzer SHALL apply a 1.3x multiplier to the signal strength, capping the final result at 1.0.
4. IF exchange flow data is unavailable (input list is empty or contains no entries with timestamps within the most recent 25 hours) or the most recent data point timestamp is older than 25 hours relative to the evaluation timestamp, THEN THE Exchange_Flow_Analyzer SHALL return a Signal_Result with signal strength 0.0 and status indicating data unavailable.
5. THE Exchange_Flow_Analyzer SHALL accept exchange flow data as a list of timestamped net-flow values (each entry containing a UTC timestamp and a net-flow amount in ETH) and an evaluation timestamp, and SHALL operate as a pure function without performing network I/O.
6. IF the input list contains fewer than 24 data points or covers a time span of less than 20 hours, THEN THE Exchange_Flow_Analyzer SHALL return a Signal_Result with signal strength 0.0 and status indicating insufficient data.

### Requirement 5: Confluence Scoring System

**User Story:** As a trader, I want all bottom signals combined into a single probability score, so that I can make decisions based on overall signal agreement rather than individual indicators.

#### Acceptance Criteria

1. THE Confluence_Scorer SHALL compute the Confluence_Score as a weighted sum: `score = (w_vol × vol_strength + w_mtf × mtf_strength + w_fund × fund_strength + w_flow × flow_strength) / (w_vol + w_mtf + w_fund + w_flow)` where default weights are: volume = 0.25, MTF RSI = 0.35, funding rate = 0.20, exchange flow = 0.20.
2. THE Confluence_Scorer SHALL produce a Confluence_Score in the range 0.0 to 1.0 inclusive for all valid inputs where each signal strength is a float in the range 0.0 to 1.0 inclusive.
3. WHEN a signal source has an `available` field set to False in its Signal_Result, THE Confluence_Scorer SHALL exclude that signal from both the numerator and denominator of the weighted average, computing the score from available signals only.
4. IF all signal sources have their `available` field set to False, THEN THE Confluence_Scorer SHALL return a Confluence_Score of 0.0 with a status field set to "no_data".
5. THE Confluence_Scorer SHALL accept configurable weight values via a configuration dataclass, and SHALL validate that all weights are non-negative (greater than or equal to 0.0).
6. IF any weight value is negative, THEN THE Confluence_Scorer SHALL raise a ValueError with a message identifying the invalid weight parameter.
7. IF all configured weights for available signals are 0.0 (resulting in a zero denominator), THEN THE Confluence_Scorer SHALL return a Confluence_Score of 0.0 with a status field set to "zero_weights".
8. THE Confluence_Scorer SHALL produce a score that satisfies: `min(strengths) <= score <= max(strengths)` when all signals are available and at least one weight is greater than 0.0 (bounded by input range property).
9. THE Confluence_Scorer SHALL produce bit-identical results when invoked twice with the same inputs (determinism property).
10. THE Confluence_Scorer SHALL include in its output metadata: the individual signal strengths used, which signals were excluded due to unavailability, and the effective weights applied (each signal's weight divided by the sum of weights of available signals) after exclusion.

### Requirement 6: Confluence Score Serialization

**User Story:** As a developer, I want to serialize and deserialize confluence score results, so that scores can be persisted to disk and transmitted between components.

#### Acceptance Criteria

1. THE Bottom_Detector SHALL serialize Confluence_Score results to JSON format containing the following required fields: score value (float), timestamp (ISO 8601 UTC string with millisecond precision), individual signal strengths (one float per signal source: volume, MTF RSI, funding rate, exchange flow), signal statuses (one string per signal source indicating available or unavailable), effective weights (one float per included signal source after exclusion), and a metadata object containing which signals were excluded and the reason for exclusion.
2. THE Bottom_Detector SHALL deserialize JSON-formatted Confluence_Score results back into the equivalent data structure, where equivalence means all required fields are present with correct types and the deserialized object passes the same validation constraints as a freshly computed Confluence_Score (score in 0.0–1.0, strengths in 0.0–1.0, weights non-negative).
3. FOR ALL valid Confluence_Score results, serializing to JSON and then deserializing SHALL produce an object equal to the original, where equality is defined as all float fields matching to at least 10 decimal digits of precision and all string and list fields matching exactly (round-trip property).
4. IF the JSON input is malformed, contains a type mismatch (e.g., string where float is expected), or is missing any of the required fields defined in criterion 1, THEN THE Bottom_Detector SHALL raise a ValueError indicating the field name that is invalid or missing and the nature of the problem (missing, wrong type, or out of range).
5. WHEN deserializing JSON that contains additional fields not defined in the schema, THE Bottom_Detector SHALL ignore the unknown fields and successfully deserialize the known required fields without raising an error.

### Requirement 7: Integration with Accumulator Swing Policy

**User Story:** As a trader, I want the bottom detector to trigger buys through the existing swing policy when confluence is high, so that the system uses the established risk management and position sizing logic.

#### Acceptance Criteria

1. WHEN the Confluence_Score exceeds a configurable entry threshold (default 0.65, valid range 0.0–1.0), THE Bottom_Detector SHALL emit a buy recommendation to the Swing_Policy_Integration interface containing: the Confluence_Score value, a list of contributing signal identifiers with their individual strengths, and the evaluation timestamp.
2. WHILE the Confluence_Score is above the entry threshold AND the existing swing policy normal buy conditions are not met (RSI above `swing_buy_rsi_max`), THE Bottom_Detector SHALL invoke the shallow-buy mechanism with tranche size equal to `shallow_tranche_pct × Confluence_Score` (e.g., at default shallow_tranche_pct of 0.20 and Confluence_Score of 0.80, tranche size = 16% of USDC balance), subject to the existing `min_trade_usd` minimum.
3. WHEN the Confluence_Score drops below a configurable exit threshold (default 0.3, valid range 0.0–1.0, must be less than the entry threshold) after the Bottom_Detector has previously emitted at least one buy recommendation in the current active period, THE Bottom_Detector SHALL stop emitting buy recommendations until the score rises above the entry threshold again.
4. THE Bottom_Detector SHALL delegate enforcement of all safety guards to the existing swing policy module by passing recommendations through the Swing_Policy_Integration interface, such that the swing policy applies its own emergency stop check, daily trade limit (`max_trades_per_day`), cooldown period (`shallow_cooldown_hours`), and minimum trade size (`min_trade_usd`) before executing any trade.
5. THE Bottom_Detector SHALL NOT trigger sells or modify the existing swing policy sell logic in any way.
6. IF the swing policy state indicates `emergency_stopped` is true, THEN THE Bottom_Detector SHALL suppress all buy recommendations regardless of the Confluence_Score.
7. IF the configured exit threshold is greater than or equal to the entry threshold, THEN THE Bottom_Detector SHALL reject the configuration at startup and report an error indicating that the exit threshold must be strictly less than the entry threshold.

### Requirement 8: Signal Data Fetching

**User Story:** As a trader, I want the bot to fetch funding rate and exchange flow data from external sources, so that the bottom detector has real-time signal inputs.

#### Acceptance Criteria

1. THE Bottom_Detector SHALL fetch ETH perpetual futures funding rates from Binance Futures API as the primary source, with Bybit as a fallback.
2. THE Bottom_Detector SHALL fetch exchange net flow data from a configurable on-chain analytics API endpoint (default: CryptoQuant or Glassnode, configurable via `BOTTOM_DETECTOR_FLOW_API` environment variable).
3. IF the primary funding rate source returns an error or timeout (exceeding 15 seconds), THEN THE Bottom_Detector SHALL attempt the fallback source with the same 15-second timeout before marking the funding rate signal as unavailable.
4. IF the exchange flow API returns an error, timeout exceeding 15 seconds, or requires authentication that is not configured, THEN THE Bottom_Detector SHALL mark the exchange flow signal as unavailable and proceed with remaining signals.
5. THE Bottom_Detector SHALL cache fetched funding rate and exchange flow data for their respective validity periods (8 hours for funding rates, 24 hours for exchange flows) to avoid redundant API calls.
6. IF cached data has expired and a fresh fetch for that signal fails (all sources exhausted or timed out), THEN THE Bottom_Detector SHALL mark that signal as unavailable rather than using stale cached data.
7. THE Bottom_Detector SHALL separate data fetching (I/O) from signal analysis (pure computation), passing fetched data to the analyzers as function arguments.
8. THE Bottom_Detector SHALL validate that a funding rate response contains a numeric value between -0.1 and 0.1 (inclusive) and that an exchange flow response contains a numeric net flow value, rejecting and marking the signal as unavailable if validation fails.

### Requirement 9: Evaluation Loop and Scheduling

**User Story:** As a trader, I want the bottom detector to evaluate signals on a regular schedule, so that buy opportunities are identified promptly.

#### Acceptance Criteria

1. THE Bottom_Detector SHALL evaluate all signals and compute the Confluence_Score once every 4 hours, aligned to UTC boundaries (00:00, 04:00, 08:00, 12:00, 16:00, 20:00), beginning evaluation within 30 seconds after each boundary time.
2. WHEN an evaluation cycle completes, THE Bottom_Detector SHALL persist the following to a JSON state file at `logs/bottom_detector_state.json`: the Confluence_Score (numeric value), each individual signal's name and boolean active/inactive result, and the evaluation timestamp in UTC ISO-8601 format.
3. THE Bottom_Detector SHALL write the state file atomically (write to temporary file, then replace) to prevent corruption from crashes mid-write.
4. WHEN the bot restarts, THE Bottom_Detector SHALL load the persisted state and skip re-evaluation if the last evaluation timestamp is less than 4 hours old relative to the current UTC time, resuming the normal schedule from the next 4-hour boundary.
5. IF the state file is missing or contains invalid JSON, THEN THE Bottom_Detector SHALL start with a fresh state (Confluence_Score of 0, all signals marked inactive, no previous evaluation timestamp) and perform an immediate evaluation.
6. THE Bottom_Detector SHALL support a `tick` mode that performs a single evaluation cycle, persists state, and exits with code 0 on success or a non-zero exit code on failure.
7. IF the state file cannot be written due to a filesystem error (disk full, permission denied, or path not found), THEN THE Bottom_Detector SHALL log the error, retain the evaluation results in memory for the current cycle, and retry writing on the next evaluation cycle.

### Requirement 10: Configuration

**User Story:** As a trader, I want to configure all bottom detector parameters via environment variables, so that I can tune signal weights and thresholds without code changes.

#### Acceptance Criteria

1. THE Bottom_Detector SHALL read configuration from environment variables with the prefix `BOTTOM_` (e.g., `BOTTOM_CONFLUENCE_THRESHOLD`, `BOTTOM_WEIGHT_VOLUME`, `BOTTOM_WEIGHT_MTF_RSI`) and from the existing `.env` file using pydantic-settings, where environment variables take precedence over values defined in the `.env` file.
2. THE Bottom_Detector SHALL use the following defaults when no environment variable is set: confluence threshold = 0.65 (valid range: 0.1–0.95), exit threshold = 0.3 (valid range: 0.05–0.9), volume weight = 0.25 (valid range: 0.0–1.0), MTF RSI weight = 0.35 (valid range: 0.0–1.0), funding rate weight = 0.20 (valid range: 0.0–1.0), exchange flow weight = 0.20 (valid range: 0.0–1.0).
3. WHEN the Bottom_Detector starts, THE Bottom_Detector SHALL validate all configuration values against their defined valid ranges and type constraints, rejecting any value that cannot be parsed as a floating-point number.
4. IF any configuration value is outside its defined valid range or cannot be parsed as the expected type, THEN THE Bottom_Detector SHALL exit with a non-zero exit code and an error message identifying the invalid variable name, the provided value, and the acceptable range.
5. IF the exit threshold is greater than or equal to the confluence threshold, THEN THE Bottom_Detector SHALL reject the configuration with an error message indicating that exit threshold must be strictly less than confluence threshold.
6. IF the sum of all signal weights (volume weight + MTF RSI weight + funding rate weight + exchange flow weight) equals zero, THEN THE Bottom_Detector SHALL reject the configuration with an error message indicating that at least one weight must be greater than zero. WHEN the sum of weights is non-zero but does not equal 1.0, THE Bottom_Detector SHALL normalize the weights by dividing each by their sum before computing the Confluence_Score.

### Requirement 11: Logging and Notifications

**User Story:** As a trader, I want comprehensive logging of bottom detector activity and Telegram alerts when confluence is high, so that I can monitor the system remotely.

#### Acceptance Criteria

1. WHEN an evaluation cycle completes, THE Bottom_Detector SHALL log at INFO level: UTC timestamp in ISO 8601 format, Confluence_Score (to 3 decimal places), individual signal strengths (each to 3 decimal places), number of available signals out of total configured signals, and whether a buy recommendation was emitted (true/false).
2. WHEN the Confluence_Score rises above the buy threshold in an evaluation AND the score was at or below the threshold in the immediately preceding evaluation, THE Bottom_Detector SHALL send a Telegram notification containing: the Confluence_Score value (to 3 decimal places), each contributing signal name with its strength value, and the action "BUY".
3. WHILE the Confluence_Score remains above the buy threshold across consecutive evaluations without having dropped to or below the threshold, THE Bottom_Detector SHALL NOT send additional Telegram notifications for that ongoing confluence event.
4. IF Telegram credentials (TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID) are not configured or are empty, THEN THE Bottom_Detector SHALL operate normally without notifications and log a warning at startup indicating which credential is missing.
5. WHEN an evaluation cycle encounters errors in one or more signal sources, THE Bottom_Detector SHALL log at WARNING level the name of each unavailable signal and the error reason (truncated to 200 characters per signal), and proceed with the remaining available signals.
6. IF a Telegram notification fails to send due to a network error or HTTP 4xx/5xx response, THEN THE Bottom_Detector SHALL log the failure at WARNING level and continue normal operation without retrying the failed message.

### Requirement 12: CLI Integration

**User Story:** As a developer, I want to run the bottom detector via CLI commands, so that it integrates with the existing project structure.

#### Acceptance Criteria

1. THE Bottom_Detector SHALL be runnable via `python -m src.bottom_detector_cli run` for continuous evaluation mode, entering a loop that evaluates every 4 hours aligned to UTC boundaries (00:00, 04:00, 08:00, 12:00, 16:00, 20:00), and SHALL log each evaluation result to standard output at INFO level.
2. THE Bottom_Detector SHALL support a `tick` subcommand (`python -m src.bottom_detector_cli tick`) that performs a single evaluation cycle, persists state to the state file, and exits with code 0 on success or a non-zero exit code on failure (data fetch error, configuration error, or state write failure).
3. THE Bottom_Detector SHALL support a `status` subcommand that prints to standard output: last evaluation timestamp (UTC ISO-8601), current Confluence_Score (to 3 decimal places), individual signal strengths (volume, MTF RSI, funding rate, exchange flow each to 3 decimal places), whether a buy recommendation is active (yes/no), and the configured confluence threshold and exit threshold values.
4. IF the state file does not exist or contains invalid JSON when `tick` or `status` is invoked, THEN THE Bottom_Detector SHALL report that no prior state is found, and for `status` exit with code 0 displaying "no evaluation data available", and for `tick` proceed with a fresh evaluation.
5. THE Bottom_Detector SHALL support a `backtest` subcommand that accepts a `--start-date` and `--end-date` argument (YYYY-MM-DD format) or a `--data-file` argument (path to CSV with columns: timestamp, open, high, low, close, volume), runs the confluence scoring on the historical data, and reports to standard output: number of buy signals generated, average Confluence_Score at signal time (to 3 decimal places), and overlap percentage with actual price bottoms where a bottom is defined as a price within 5% of the lowest close in a rolling 7-day window.
6. WHEN the `run` subcommand is interrupted via SIGINT, THE Bottom_Detector SHALL persist current state to the state file and exit with code 0.

### Requirement 13: Confluence Scorer Correctness Properties

**User Story:** As a developer, I want to verify that the confluence scoring system produces mathematically correct results, so that trading decisions are based on reliable computations.

#### Acceptance Criteria

1. FOR ALL valid Signal_Result inputs where all signal strengths are 0.0, THE Confluence_Scorer SHALL produce a Confluence_Score of exactly 0.0 (zero-input property).
2. FOR ALL valid Signal_Result inputs where all signal strengths are 1.0, THE Confluence_Scorer SHALL produce a Confluence_Score of exactly 1.0 (max-input property).
3. FOR ALL valid weight configurations and signal inputs, THE Confluence_Scorer SHALL produce a score that is monotonically non-decreasing when any individual signal strength increases while others remain constant (monotonicity property).
4. FOR ALL valid inputs, excluding a signal with strength 0.0 from the computation SHALL NOT decrease the Confluence_Score (zero-exclusion property).
5. FOR ALL valid inputs where exactly one signal is available, THE Confluence_Scorer SHALL produce a score equal to that signal's strength (single-signal identity property).
