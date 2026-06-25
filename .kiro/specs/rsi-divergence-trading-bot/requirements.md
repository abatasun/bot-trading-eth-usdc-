# Requirements Document

## Introduction

This feature adds an RSI Divergence Trading Bot to the existing ETH/USDC Base trading bot project. The bot detects bullish and bearish RSI divergences on 5-minute candles (with a 5-day lookback window) and executes full swaps (100% of available balance) on Uniswap V3 (Base network) for the ETH/USDC pair. Unlike the existing accumulator_swing strategy (which uses RSI thresholds, Bollinger Bands, and multi-timeframe filters on 1H candles), this strategy focuses purely on RSI divergence patterns on a shorter timeframe for binary all-in/all-out positioning.

## Glossary

- **RSI_Divergence_Detector**: The module responsible for computing RSI values and identifying bullish/bearish divergence patterns between price action and RSI indicator values.
- **Divergence_Bot**: The main orchestrator module that runs the trading loop, coordinates signal detection, and triggers swap execution on each 5-minute candle close.
- **Swap_Executor**: The module responsible for executing full swaps on Uniswap V3 SwapRouter02 on Base network (reuses existing `UniswapV3Executor` infrastructure).
- **OHLCV_Fetcher**: The module responsible for fetching 5-minute candle data from a data provider (extends existing `OHLCVClient` with 5m timeframe support).
- **Bullish_Divergence**: A pattern where price makes a lower-low while RSI makes a higher-low over the lookback window, indicating potential upward reversal (buy signal).
- **Bearish_Divergence**: A pattern where price makes a higher-high while RSI makes a lower-high over the lookback window, indicating potential downward reversal (sell signal).
- **Lookback_Window**: The number of 5-minute candles used for divergence detection, equivalent to 5 days of data (1440 candles at 5-minute intervals).
- **Pivot_Point**: A local high or low in price or RSI used to compare successive peaks/troughs for divergence detection.
- **Full_Swap**: Converting 100% of the available balance of one token to the other token in a single Uniswap V3 swap transaction.
- **Candle_Close**: The moment a 5-minute candle completes and its final OHLCV values are confirmed.

## Requirements

### Requirement 1: RSI Calculation

**User Story:** As a trader, I want the bot to compute RSI(14) on 5-minute candles, so that divergence detection has accurate indicator values.

#### Acceptance Criteria

1. THE RSI_Divergence_Detector SHALL compute RSI using Wilder smoothing (exponential moving average with alpha = 1/14) with a period of 14 on 5-minute close prices.
2. IF fewer than 28 candles are available in the input array, THEN THE RSI_Divergence_Detector SHALL return a status indicating insufficient data and shall not produce an RSI value or proceed with divergence evaluation.
3. THE RSI_Divergence_Detector SHALL produce RSI values in the range 0 to 100 inclusive for all valid inputs, where a valid input is an array of close prices containing at least 28 values, each being a positive finite number greater than zero.
4. IF all close prices in the lookback window are identical (average loss equals zero), THEN THE RSI_Divergence_Detector SHALL return an RSI value of 100.
5. IF any close price in the input array is zero, negative, or non-finite (NaN/Infinity), THEN THE RSI_Divergence_Detector SHALL reject the input and return a status indicating invalid price data.

### Requirement 2: Pivot Point Detection

**User Story:** As a trader, I want the bot to identify local highs and lows in both price and RSI, so that divergence patterns can be compared across successive pivot points.

#### Acceptance Criteria

1. THE RSI_Divergence_Detector SHALL identify a candle as a pivot high when that candle's high is greater than or equal to the highs of the 5 candles immediately before and the 5 candles immediately after it within the Lookback_Window.
2. THE RSI_Divergence_Detector SHALL identify a candle as a pivot low when that candle's low is less than or equal to the lows of the 5 candles immediately before and the 5 candles immediately after it within the Lookback_Window.
3. THE RSI_Divergence_Detector SHALL identify RSI pivot highs and RSI pivot lows by applying the same 5-bar left/right comparison logic to the RSI value computed at each candle's close.
4. IF the Lookback_Window contains fewer than 2 pivot highs or fewer than 2 pivot lows, THEN THE RSI_Divergence_Detector SHALL report no divergence detected for that pivot type.
5. THE RSI_Divergence_Detector SHALL only consider a candle as a pivot candidate if at least 5 candles exist both before and after it within the Lookback_Window, discarding candidates that lack the full 5-bar context on either side.
6. THE RSI_Divergence_Detector SHALL associate each price pivot with the RSI value at the same candle, so that divergence comparison uses the price pivot point and its corresponding RSI value.

### Requirement 3: Bullish Divergence Detection

**User Story:** As a trader, I want the bot to detect bullish divergence (price lower-low with RSI higher-low), so that buy signals are generated at potential reversal points.

#### Acceptance Criteria

1. WHEN the two most recent price pivot lows within the Lookback_Window show a lower-low (second pivot low price < first pivot low price) AND the two most recent RSI pivot lows within the Lookback_Window show a higher-low (second RSI pivot low > first RSI pivot low), AND the two price pivot lows are separated by at least 20 candles (100 minutes) between their respective timestamps, THE RSI_Divergence_Detector SHALL emit a bullish divergence signal. Price pivot lows and RSI pivot lows are each selected independently as the two most recent of their respective type within the window.
2. THE RSI_Divergence_Detector SHALL only compare pivot lows that occurred within the 1440-candle Lookback_Window (5 days of 5-minute candles).
3. WHEN a bullish divergence signal is emitted, THE RSI_Divergence_Detector SHALL include in the signal metadata: the timestamps of both price pivot lows, the price values at both price pivot lows, the timestamps of both RSI pivot lows, and the RSI values at both RSI pivot lows.
4. IF the two most recent price pivot lows and RSI pivot lows that formed the bullish divergence have already been used to emit a signal in a prior evaluation cycle, THEN THE RSI_Divergence_Detector SHALL suppress the duplicate signal and emit no bullish divergence for that cycle.
5. THE RSI_Divergence_Detector SHALL only consider a bullish divergence valid if the most recent price pivot low and the most recent RSI pivot low used in the comparison occurred within 50 candles (250 minutes) of each other.

### Requirement 4: Bearish Divergence Detection

**User Story:** As a trader, I want the bot to detect bearish divergence (price higher-high with RSI lower-high), so that sell signals are generated at potential reversal points.

#### Acceptance Criteria

1. WHEN the two most recent price pivot highs within the Lookback_Window show a higher-high (second pivot high price > first pivot high price) AND the two most recent RSI pivot highs (identified independently using the same 5-bar comparison logic) show a lower-high (second RSI pivot high < first RSI pivot high), THE RSI_Divergence_Detector SHALL emit a bearish divergence signal.
2. THE RSI_Divergence_Detector SHALL only compare pivot highs that occurred within the 1440-candle Lookback_Window (5 days of 5-minute candles) and that are separated by at least 20 candles (100 minutes) between their respective timestamps.
3. WHEN a bearish divergence signal is emitted, THE RSI_Divergence_Detector SHALL include the timestamps, price high values, and RSI values of both pivot high pairs in the signal metadata.
4. IF the Lookback_Window contains 2 or more price pivot highs but fewer than 2 RSI pivot highs, THEN THE RSI_Divergence_Detector SHALL report no bearish divergence detected for that evaluation cycle.
5. THE RSI_Divergence_Detector SHALL only consider a bearish divergence valid if the most recent price pivot high and the most recent RSI pivot high used in the comparison occurred within 50 candles (250 minutes) of each other.
6. IF the two most recent price pivot highs and RSI pivot highs that formed the bearish divergence have already been used to emit a signal in a prior evaluation cycle, THEN THE RSI_Divergence_Detector SHALL suppress the duplicate signal and emit no bearish divergence for that cycle.

### Requirement 5: Divergence Detection Round-Trip Property

**User Story:** As a developer, I want to verify that the divergence detector produces consistent results, so that signal generation is deterministic and reliable.

#### Acceptance Criteria

1. FOR ALL valid OHLCV candle arrays of length 100 to 1440 (where valid means: open, high, low, close > 0; high >= open, high >= close, high >= low; low <= open, low <= close; volume >= 0), running the RSI_Divergence_Detector twice on the same input SHALL produce bit-identical output signals including signal type and all metadata values (determinism property).
2. FOR ALL valid OHLCV candle arrays of length 100 to 1440, THE RSI_Divergence_Detector SHALL emit at most one signal type per evaluation (either bullish, bearish, or no signal — never both simultaneously).
3. WHEN a bullish divergence is detected, THE RSI_Divergence_Detector SHALL confirm that the reported price pivot lows satisfy strict lower-low (second < first) AND the reported RSI pivot lows satisfy strict higher-low (second > first) using the same values present in the signal metadata (self-consistency property).
4. WHEN a bearish divergence is detected, THE RSI_Divergence_Detector SHALL confirm that the reported price pivot highs satisfy strict higher-high (second > first) AND the reported RSI pivot highs satisfy strict lower-high (second < first) using the same values present in the signal metadata (self-consistency property).

### Requirement 6: 5-Minute OHLCV Data Fetching

**User Story:** As a trader, I want the bot to fetch 5-minute candle data for ETH/USDC, so that divergence detection operates on the correct timeframe.

#### Acceptance Criteria

1. THE OHLCV_Fetcher SHALL support fetching 5-minute candles for the ETH/USDC pair from Binance public API as the primary data source.
2. WHEN an evaluation cycle is triggered every 5 minutes, THE OHLCV_Fetcher SHALL fetch a minimum of 1468 candles (1440 candles covering 5 days plus 28 candles warmup for RSI calculation), issuing multiple paginated requests if the data source limits responses to 1000 candles per request.
3. IF the primary data source returns an HTTP error status (4xx or 5xx), a connection timeout exceeding 30 seconds, or a response containing fewer than 1468 valid candles after pagination, THEN THE OHLCV_Fetcher SHALL fall back to GeckoTerminal as the first alternative, and to DexScreener as the second alternative if GeckoTerminal also fails.
4. IF all data sources fail after 3 retry attempts per source with exponential backoff, THEN THE OHLCV_Fetcher SHALL log the error, send a Telegram notification, and retry on the next 5-minute cycle.
5. THE OHLCV_Fetcher SHALL validate that each returned candle contains non-zero open, high, low, close values and that high >= low, discarding any malformed candles, and SHALL reject the entire dataset if fewer than 1468 valid candles remain after validation.

### Requirement 7: Trading Loop Execution

**User Story:** As a trader, I want the bot to check for divergence signals every 5 minutes on candle close, so that trades are executed promptly when signals appear.

#### Acceptance Criteria

1. THE Divergence_Bot SHALL evaluate divergence signals once every 5 minutes, starting evaluation within 5 seconds after each 5-minute candle close timestamp, aligned to UTC clock boundaries (e.g., :00, :05, :10, ..., :55 of each hour), using the system UTC clock to determine candle close times.
2. WHEN a bullish divergence signal is detected AND the wallet holds more than 1 USDC, THE Divergence_Bot SHALL trigger a full swap of all available USDC to ETH.
3. WHEN a bearish divergence signal is detected AND the wallet holds more than 0.0001 ETH above the gas reserve (0.005 ETH), THE Divergence_Bot SHALL trigger a full swap of all available ETH (minus gas reserve) to USDC.
4. WHEN a bullish divergence signal is detected AND the wallet holds 1 USDC or less, THE Divergence_Bot SHALL log the signal as "already positioned in ETH" and take no swap action.
5. WHEN a bearish divergence signal is detected AND the wallet holds 0.0001 ETH or less above the gas reserve, THE Divergence_Bot SHALL log the signal as "already positioned in USDC" and take no swap action.
6. THE Divergence_Bot SHALL maintain a minimum ETH reserve of 0.005 ETH for gas fees and exclude this amount from sell swaps.
7. IF a swap transaction fails or reverts, THEN THE Divergence_Bot SHALL log the failure reason, preserve the pre-swap wallet balances, and retry the swap on the next 5-minute evaluation cycle.
8. WHILE a swap transaction from the current cycle is pending confirmation, THE Divergence_Bot SHALL skip signal evaluation until the pending transaction is confirmed or has failed.
9. THE Divergence_Bot SHALL enforce a minimum cooldown of 30 minutes (6 evaluation cycles) between consecutive swap executions, skipping any divergence signal that occurs within the cooldown period and logging it as "signal suppressed: cooldown active".

### Requirement 8: Full Swap Execution on Uniswap V3

**User Story:** As a trader, I want the bot to execute full balance swaps on Uniswap V3 (Base network), so that positions are fully rotated on each divergence signal.

#### Acceptance Criteria

1. WHEN a divergence signal triggers a swap from ETH to USDC, THE Swap_Executor SHALL swap the entire ETH balance minus the gas reserve (configured via `min_eth_for_gas`, default 0.005 ETH) through the Uniswap V3 SwapRouter02 contract on Base network (address 0x2626664c2603336E57B271c5C0b26F421741e481).
2. WHEN a divergence signal triggers a swap from USDC to ETH, THE Swap_Executor SHALL swap the entire USDC token balance through the Uniswap V3 SwapRouter02 contract on Base network.
3. THE Swap_Executor SHALL use the QuoterV2 contract (address 0x3d4e44Eb1374240CE5F1B871ab261CD16335B76a) to determine the expected output amount before executing a swap.
4. IF the QuoterV2 call reverts or returns zero, THEN THE Swap_Executor SHALL compute a fallback expected output using the current pool spot price obtained from the Uniswap V3 pool's slot0() function and apply slippage protection to that fallback value.
5. THE Swap_Executor SHALL apply a maximum slippage tolerance of 0.5% (50 basis points) when calculating amountOutMinimum, and set a transaction deadline of 120 seconds from submission time.
6. IF the estimated gas cost (gas price multiplied by estimated gas units) exceeds 0.0005 ETH, THEN THE Swap_Executor SHALL skip the swap, log a warning including the estimated gas cost, and retry on the next divergence signal.
7. IF a swap transaction reverts, THEN THE Swap_Executor SHALL retry up to 3 times with exponential backoff (5s, 15s, 45s) before logging a failure and sending a Telegram notification.
8. THE Swap_Executor SHALL use the 0.05% fee tier pool (fee = 500) for ETH/USDC swaps by default.
9. WHEN a swap requires token spending, THE Swap_Executor SHALL verify that the SwapRouter02 contract has sufficient token allowance and, if not, submit an approval transaction for the maximum uint256 amount before executing the swap.

### Requirement 9: Paper Trading Mode

**User Story:** As a trader, I want to run the RSI divergence bot in paper mode first, so that I can validate the strategy without risking real funds.

#### Acceptance Criteria

1. WHILE the configuration is set to paper mode, THE Divergence_Bot SHALL simulate swaps using the existing paper broker infrastructure without sending on-chain transactions.
2. WHILE in paper mode, THE Divergence_Bot SHALL track simulated balances (ETH and USDC) starting from configurable initial values, and apply a 0.3% fee deduction and 0.5% slippage simulation per simulated swap.
3. THE Divergence_Bot SHALL append all paper trades to a CSV file with columns: timestamp, signal_type, direction, amount_in, amount_out, price, fee, eth_balance, usdc_balance.
4. THE Divergence_Bot SHALL support switching between paper and live mode via the TRADING_MODE environment variable, accepting only the values "paper" or "live".
5. IF the TRADING_MODE environment variable is set to an unrecognized value or is empty, THEN THE Divergence_Bot SHALL refuse to start and log an error message indicating the accepted values are "paper" or "live".
6. IF the TRADING_MODE is set to "live" and the PRIVATE_KEY environment variable is not configured, THEN THE Divergence_Bot SHALL refuse to start and log an error message indicating that a private key is required for live mode.

### Requirement 10: State Persistence and Recovery

**User Story:** As a trader, I want the bot to persist its state across restarts, so that it resumes correctly without duplicate signals or missed trades.

#### Acceptance Criteria

1. THE Divergence_Bot SHALL persist the following fields to a JSON state file (located at `logs/rsi_divergence_state.json` relative to the project root, configurable via `RSI_DIV_STATE_FILE` environment variable) after every evaluation cycle: current position state (holding ETH or holding USDC), last signal timestamp (UTC epoch seconds), last trade action (buy or sell), last trade price, last trade amount, and the updated_at timestamp.
2. THE Divergence_Bot SHALL write the state file atomically (write to a temporary file, then replace) so that a crash mid-write does not produce a corrupted state file.
3. WHEN the bot restarts, THE Divergence_Bot SHALL load the persisted state and skip any candle whose close timestamp is less than or equal to the last signal timestamp recorded in the state file, resuming evaluation from the first candle with a close timestamp after that value.
4. IF the state file contains invalid JSON, has a mismatched version number, or is missing, THEN THE Divergence_Bot SHALL start with a fresh default state (no position assumed), read current wallet balances to determine position (holding ETH if ETH balance exceeds 0.001 ETH, otherwise holding USDC), and log a warning indicating the reason for state reset.
5. IF the bot restarts and the elapsed time since the state file's updated_at timestamp exceeds 10 minutes (2 missed evaluation cycles), THEN THE Divergence_Bot SHALL log a warning indicating the gap duration before resuming normal operation.

### Requirement 11: Telegram Notifications

**User Story:** As a trader, I want to receive Telegram notifications for trades and errors, so that I can monitor the bot remotely.

#### Acceptance Criteria

1. WHEN a swap is executed (paper or live), THE Divergence_Bot SHALL send a Telegram notification containing: signal type (bullish/bearish divergence), direction (BUY ETH / SELL ETH), amount swapped, execution price, and resulting ETH and USDC balances.
2. WHEN an error occurs that prevents normal operation for more than 3 consecutive cycles, THE Divergence_Bot SHALL send a Telegram alert with the error description (truncated to 500 characters if longer) and SHALL NOT send another alert for the same persistent error within 15 minutes.
3. WHEN the bot starts or stops, THE Divergence_Bot SHALL send a Telegram notification indicating the event and current mode (paper/live).
4. IF Telegram credentials are not configured (TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID is empty or missing), THEN THE Divergence_Bot SHALL operate normally without notifications and log a warning at startup.
5. IF a Telegram notification fails to send (network error or HTTP 4xx/5xx), THEN THE Divergence_Bot SHALL log the failure and continue normal operation without retrying the failed message.

### Requirement 12: Logging and Trade History

**User Story:** As a trader, I want comprehensive logging of all bot activity, so that I can review performance and debug issues.

#### Acceptance Criteria

1. WHEN an evaluation cycle completes, THE Divergence_Bot SHALL log at INFO level: UTC timestamp, current RSI value (to 2 decimal places), number of pivot points found, divergence detected (yes/no), divergence type (bullish/bearish/none), and action taken (BUY, SELL, or HOLD).
2. WHEN a swap is executed (paper or live), THE Divergence_Bot SHALL append a row to the trade history CSV file containing at minimum: UTC timestamp, mode (paper/live), action (BUY/SELL), reason, execution price, ETH amount, USDC amount, fee in USD, and resulting portfolio balances (ETH and USDC).
3. WHEN a 5-minute evaluation occurs, THE Divergence_Bot SHALL log at DEBUG level an indicator snapshot containing: RSI value, number of pivot highs and pivot lows detected, divergence type (bullish/bearish/none), and the RSI values and price levels at the divergence pivot points (if divergence is detected).
4. IF the trade history CSV file does not exist at startup, THEN THE Divergence_Bot SHALL create the file with a header row matching the defined column schema before logging any trades.

### Requirement 13: CLI Integration

**User Story:** As a developer, I want to run the RSI divergence bot via a CLI command, so that it integrates with the existing project structure.

#### Acceptance Criteria

1. THE Divergence_Bot SHALL be runnable via `python -m src.rsi_divergence_cli paper run` for paper trading mode, entering a continuous loop that evaluates every 5 minutes aligned to candle close.
2. THE Divergence_Bot SHALL be runnable via `python -m src.rsi_divergence_cli live run` for live trading mode, requiring explicit user confirmation (a `--yes` flag or interactive prompt) before executing real transactions.
3. THE Divergence_Bot SHALL support a `tick` subcommand (`python -m src.rsi_divergence_cli paper tick`) that performs a single evaluation cycle, persists state, and exits with code 0 on success or a non-zero exit code on failure.
4. THE Divergence_Bot SHALL support a `status` subcommand that displays the current mode, last update timestamp, open position details (side, entry price, size), last signal (type and timestamp), and USDC balance.
5. THE Divergence_Bot SHALL support a `backtest` subcommand that runs the divergence strategy on historical 5-minute candle data and reports performance metrics.
6. IF the state file does not exist when `tick` or `status` is invoked, THEN THE Divergence_Bot SHALL report that no state is found and exit with code 0 without performing any trade action.
7. WHEN the `run` subcommand is interrupted via SIGINT (Ctrl+C), THE Divergence_Bot SHALL persist current state to the state file and exit with code 0.

### Requirement 14: Backtest Module

**User Story:** As a trader, I want to backtest the RSI divergence strategy on historical data, so that I can evaluate performance before deploying.

#### Acceptance Criteria

1. THE Divergence_Bot backtest module SHALL simulate the RSI divergence strategy on historical 5-minute OHLCV data, applying the same entry and exit logic (divergence detection, signal generation) as the live trading module.
2. THE Divergence_Bot backtest module SHALL report the following metrics upon completion: total number of trades, win rate (percentage of trades closed with PnL >= 0), total return percentage relative to starting equity, maximum drawdown percentage (peak-to-trough decline in equity), profit factor (gross profit divided by absolute gross loss), and Sharpe ratio.
3. THE Divergence_Bot backtest module SHALL apply a 0.3% fee per swap and 0.5% slippage simulation to both entry and exit trades, deducting costs from the effective execution price.
4. THE Divergence_Bot backtest module SHALL accept the following CLI arguments with their default values and valid ranges: lookback window size (default: 1440, range: 100 to 5000 candles), RSI period (default: 14, range: 2 to 50), and pivot detection bars (default: 5, range: 1 to 20).
5. IF the provided historical data contains fewer than 200 candles after accounting for the indicator warmup period, THEN THE Divergence_Bot backtest module SHALL exit with an error message indicating insufficient data and specifying the minimum number of candles required.
6. WHEN the backtest completes, THE Divergence_Bot backtest module SHALL print the performance metrics as a formatted summary table to standard output and return a zero exit code.
7. IF any CLI argument value falls outside its valid range, THEN THE Divergence_Bot backtest module SHALL reject the input with an error message indicating the parameter name, the provided value, and the acceptable range.
8. THE Divergence_Bot backtest module SHALL accept historical data from either: (a) a local CSV file path provided via the `--data-file` CLI argument containing columns timestamp, open, high, low, close, volume; or (b) fetched automatically via the OHLCV_Fetcher using `--start-date` and `--end-date` CLI arguments in YYYY-MM-DD format.

### Requirement 15: Configuration

**User Story:** As a trader, I want to configure the RSI divergence bot parameters via environment variables, so that I can tune the strategy without code changes.

#### Acceptance Criteria

1. THE Divergence_Bot SHALL read configuration from environment variables with the prefix `RSI_DIV_` (e.g., `RSI_DIV_RSI_PERIOD`, `RSI_DIV_LOOKBACK_DAYS`, `RSI_DIV_PIVOT_BARS`) and from a `.env` file using pydantic-settings.
2. THE Divergence_Bot SHALL use the following defaults when no environment variable is set: RSI period = 14 (valid range: 2–100), lookback = 5 days i.e. 1440 candles (valid range: 1–30 days), pivot detection bars = 5 (valid range: 1–50), slippage = 50 bps (valid range: 1–500), gas limit = 0.0005 ETH (valid range: 0.0001–0.01).
3. WHEN the Divergence_Bot starts, THE Divergence_Bot SHALL validate all configuration values against their defined valid ranges and type constraints.
4. IF any configuration value is invalid, THEN THE Divergence_Bot SHALL exit with a non-zero exit code and an error message that identifies the invalid variable name and the reason for rejection.
5. THE Divergence_Bot SHALL share common configuration (RPC_HTTP_URL, PRIVATE_KEY, POOL_ADDRESS, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID) with the existing bot infrastructure by reading them from the same `.env` file without the `RSI_DIV_` prefix.
6. IF a required common variable (RPC_HTTP_URL or PRIVATE_KEY) is missing or empty when TRADING_MODE is `live`, THEN THE Divergence_Bot SHALL exit with a non-zero exit code and an error message identifying the missing variable.
