# Requirements Document

## Introduction

Dokumen ini mendefinisikan requirements untuk Altcoin Top Detector — kebalikan dari Bottom Detector yang sudah ada. Top Detector mendeteksi kapan altcoin berada dalam kondisi overbought/overextended dan kemungkinan besar akan mengalami koreksi (local top).

Saat ini, sistem sudah memiliki Multi-Asset Bottom Detector yang memonitor 11 altcoin (ETH, BTC, SOL, XRP, DOGE, XLM, AVAX, NEAR, SUI, LTC, TRX) untuk mendeteksi kondisi oversold. Top Detector akan menjadi komplemen dari sistem tersebut — menggunakan arsitektur yang sama (confluence scoring, per-asset state, Telegram alerts) tetapi dengan logika terbalik: mendeteksi overbought alih-alih oversold.

Detector ini menggunakan data spot dari Binance (free API) dan berjalan pada boundary 4H UTC (sama seperti Bottom Detector). Sinyal yang digunakan: RSI overbought multi-timeframe, price overextension di atas EMA, funding rate positif ekstrem, bearish divergence pada volume, dan Bollinger Band upper breach.

## Glossary

- **Top_Detector**: Komponen utama yang mengevaluasi multiple sinyal overbought untuk setiap altcoin dan menghasilkan confluence score (0.0–1.0) yang mengindikasikan probabilitas local top.
- **Confluence_Score**: Nilai numerik (0.0 sampai 1.0) yang merepresentasikan kekuatan gabungan sinyal-sinyal overbought. Semakin tinggi nilainya, semakin besar kemungkinan altcoin berada di local top.
- **RSI_Overbought_Analyzer**: Analyzer yang mendeteksi kondisi RSI overbought (>70-80) pada multiple timeframe (4H, Daily, Weekly) sebagai indikasi overextension.
- **EMA_Overextension_Analyzer**: Analyzer yang mengukur seberapa jauh harga di atas EMA50, mengindikasikan overextension yang rentan koreksi.
- **Funding_Rate_Analyzer**: Analyzer yang mendeteksi funding rate positif ekstrem (terlalu banyak long positions, overleveraged) sebagai indikasi euphoria.
- **Bearish_Divergence_Analyzer**: Analyzer yang mendeteksi bearish divergence — harga membuat higher high tetapi RSI/volume menurun, mengindikasikan momentum melemah.
- **Bollinger_Band_Analyzer**: Analyzer yang mendeteksi breach pada upper Bollinger Band sebagai indikasi harga overextended secara statistik.
- **Signal_Result**: Struktur data standar dari setiap analyzer berisi: signal_type (string), strength (0.0–1.0), available (boolean), status (string), timestamp (int), dan metadata (dict).
- **Detector_State**: State persisten per-asset yang disimpan ke JSON file, berisi: last evaluation timestamp, confluence score terakhir, status setiap sinyal, dan notification deduplication state.
- **Confluence_Scorer**: Komponen yang menghitung weighted average dari semua sinyal yang tersedia, menghasilkan Confluence_Score final.
- **Asset_List**: Daftar 11 altcoin yang dimonitor: ETH, BTC, SOL, XRP, DOGE, XLM, AVAX, NEAR, SUI, LTC, TRX.
- **Overextension_Percentage**: Persentase jarak harga di atas EMA50, dihitung sebagai `(close - ema50) / ema50 * 100`.

## Requirements

### Requirement 1: Multi-Asset Evaluation

**User Story:** Sebagai operator bot, saya ingin Top Detector memonitor 11 altcoin secara paralel, sehingga saya mendapat notifikasi ketika salah satu altcoin menunjukkan tanda-tanda local top.

#### Acceptance Criteria

1. THE Top_Detector SHALL evaluate the following 11 assets from the Asset_List: ETH, BTC, SOL, XRP, DOGE, XLM, AVAX, NEAR, SUI, LTC, TRX.
2. WHEN an evaluation cycle starts, THE Top_Detector SHALL fetch 4H candle data from Binance spot API for each asset in the Asset_List using the trading pair format {SYMBOL}USDT.
3. THE Top_Detector SHALL evaluate all assets concurrently using asyncio, with independent error handling per asset so that a failure on one asset does not block evaluation of other assets.
4. IF candle data fetch fails for an asset, THEN THE Top_Detector SHALL log a warning for that asset and skip its evaluation for the current cycle without affecting other assets.
5. THE Top_Detector SHALL support configurable asset list via the TOP_MULTI_ASSETS environment variable (comma-separated symbols), defaulting to the full Asset_List when unset.
6. WHEN the TOP_MULTI_ASSETS environment variable contains an invalid symbol (non-alphanumeric characters), THE Top_Detector SHALL exit with a non-zero code and an error message identifying the invalid symbol.

### Requirement 2: RSI Overbought Signal

**User Story:** Sebagai operator bot, saya ingin mendeteksi kondisi RSI overbought pada multiple timeframe, sehingga saya bisa mengidentifikasi altcoin yang sudah terlalu overextended dari sisi momentum.

#### Acceptance Criteria

1. WHEN 4H candle data is available (minimum 50 bars), THE RSI_Overbought_Analyzer SHALL compute RSI(14) for three timeframes: 4H (from raw candles), Daily (resampled from 4H), and Weekly (resampled from 4H).
2. THE RSI_Overbought_Analyzer SHALL consider RSI overbought when the value exceeds a configurable threshold (default 70 for 4H, 75 for Daily, 80 for Weekly).
3. THE RSI_Overbought_Analyzer SHALL produce signal strength based on the number of confirming timeframes: 0 timeframes = 0.0, 1 timeframe = 0.3, 2 timeframes = 0.6, 3 timeframes = 1.0.
4. THE RSI_Overbought_Analyzer SHALL be implemented as a pure function that accepts candle data and configuration parameters as arguments and returns a Signal_Result without performing any I/O.
5. IF the candle data contains fewer than 50 bars, THEN THE RSI_Overbought_Analyzer SHALL return a Signal_Result with strength 0.0 and status "insufficient_data".
6. THE RSI_Overbought_Analyzer SHALL resample 4H candles to Daily using UTC day boundaries (daily high = max of constituent 4H highs, daily low = min of constituent 4H lows, daily volume = sum of constituent 4H volumes, daily open = first 4H open, daily close = last 4H close).
7. FOR ANY valid candle array, running the RSI_Overbought_Analyzer twice on the same input SHALL produce identical Signal_Result values.

### Requirement 3: EMA Overextension Signal

**User Story:** Sebagai operator bot, saya ingin mendeteksi ketika harga altcoin terlalu jauh di atas EMA50, sehingga saya bisa mengidentifikasi kondisi overextended yang rentan koreksi.

#### Acceptance Criteria

1. WHEN 4H candle data is available (minimum 60 bars), THE EMA_Overextension_Analyzer SHALL compute EMA50 dan menghitung Overextension_Percentage sebagai `(close - ema50) / ema50 * 100`.
2. THE EMA_Overextension_Analyzer SHALL produce signal strength 0.0 when Overextension_Percentage is below a configurable minimum threshold (default 8%).
3. WHEN Overextension_Percentage exceeds the minimum threshold, THE EMA_Overextension_Analyzer SHALL produce signal strength scaled linearly: `min(1.0, (overextension_pct - min_threshold) / (max_threshold - min_threshold))`, where max_threshold defaults to 20%.
4. THE EMA_Overextension_Analyzer SHALL be implemented as a pure function that accepts candle data and configuration parameters as arguments and returns a Signal_Result without performing any I/O.
5. IF the candle data contains fewer than 60 bars, THEN THE EMA_Overextension_Analyzer SHALL return a Signal_Result with strength 0.0 and status "insufficient_data".
6. IF the close price is below EMA50 (negative overextension), THEN THE EMA_Overextension_Analyzer SHALL return a Signal_Result with strength 0.0.

### Requirement 4: Funding Rate Positive Signal

**User Story:** Sebagai operator bot, saya ingin mendeteksi funding rate positif yang ekstrem, sehingga saya bisa mengidentifikasi kondisi overleveraged (terlalu banyak long) yang sering mendahului koreksi.

#### Acceptance Criteria

1. WHEN funding rate data is available and the most recent entry is within the staleness window (default 9 hours from evaluation timestamp), THE Funding_Rate_Analyzer SHALL evaluate the funding rate for overbought conditions.
2. THE Funding_Rate_Analyzer SHALL produce signal strength 0.0 when the funding rate is below a configurable positive threshold (default +0.0001, yaitu +0.01%).
3. WHEN the funding rate exceeds the positive threshold, THE Funding_Rate_Analyzer SHALL produce signal strength: `min(1.0, (rate - threshold) / (extreme_rate - threshold))`, where extreme_rate defaults to +0.001 (+0.1%).
4. WHEN 3 or more consecutive funding rate entries are positive (each spaced within 9 hours), THE Funding_Rate_Analyzer SHALL apply a 1.5x multiplier to the signal strength (capped at 1.0).
5. THE Funding_Rate_Analyzer SHALL be implemented as a pure function that accepts funding rate entries and configuration parameters as arguments and returns a Signal_Result without performing any I/O.
6. IF the funding rate data is empty or the most recent entry is older than the staleness window, THEN THE Funding_Rate_Analyzer SHALL return a Signal_Result with strength 0.0, available false, and status "unavailable".
7. THE Top_Detector SHALL fetch funding rate data from Binance Futures API for each asset using the {SYMBOL}USDT perpetual contract.

### Requirement 5: Bearish Divergence Signal

**User Story:** Sebagai operator bot, saya ingin mendeteksi bearish divergence (harga naik tapi momentum menurun), sehingga saya bisa mengidentifikasi potensi reversal dari local top.

#### Acceptance Criteria

1. WHEN 4H candle data is available (minimum 50 bars), THE Bearish_Divergence_Analyzer SHALL detect bearish divergence by comparing price pivots (higher highs) with RSI pivots (lower highs).
2. THE Bearish_Divergence_Analyzer SHALL use a configurable pivot lookback period (default 5 bars for 4H) to identify swing highs in both price and RSI.
3. WHEN a bearish divergence is detected (price higher high + RSI lower high within a configurable window of 20 bars), THE Bearish_Divergence_Analyzer SHALL produce signal strength based on the magnitude of the RSI decline: `min(1.0, rsi_decline / max_rsi_decline)`, where max_rsi_decline defaults to 15 points.
4. THE Bearish_Divergence_Analyzer SHALL also check volume divergence: IF the most recent price high has lower volume than the previous price high, THEN THE Bearish_Divergence_Analyzer SHALL apply a 1.3x multiplier to the signal strength (capped at 1.0).
5. THE Bearish_Divergence_Analyzer SHALL be implemented as a pure function that accepts candle data and configuration parameters as arguments and returns a Signal_Result without performing any I/O.
6. IF no bearish divergence is detected within the lookback window, THEN THE Bearish_Divergence_Analyzer SHALL return a Signal_Result with strength 0.0.

### Requirement 6: Bollinger Band Upper Breach Signal

**User Story:** Sebagai operator bot, saya ingin mendeteksi ketika harga menembus upper Bollinger Band, sehingga saya bisa mengidentifikasi kondisi overextended secara statistik.

#### Acceptance Criteria

1. WHEN 4H candle data is available (minimum 30 bars), THE Bollinger_Band_Analyzer SHALL compute Bollinger Bands with configurable period (default 20) and standard deviation multiplier (default 2.0).
2. THE Bollinger_Band_Analyzer SHALL produce signal strength 0.0 when the close price is at or below the upper Bollinger Band.
3. WHEN the close price exceeds the upper Bollinger Band, THE Bollinger_Band_Analyzer SHALL produce signal strength scaled by how far price is above the band: `min(1.0, (close - upper_band) / (band_width * breach_scale))`, where breach_scale defaults to 0.5.
4. THE Bollinger_Band_Analyzer SHALL be implemented as a pure function that accepts candle data and configuration parameters as arguments and returns a Signal_Result without performing any I/O.
5. IF the candle data contains fewer than 30 bars, THEN THE Bollinger_Band_Analyzer SHALL return a Signal_Result with strength 0.0 and status "insufficient_data".
6. IF the Bollinger Band width is zero (flat market, zero standard deviation), THEN THE Bollinger_Band_Analyzer SHALL return a Signal_Result with strength 0.0 and status "flat_market".

### Requirement 7: Confluence Scoring

**User Story:** Sebagai operator bot, saya ingin semua sinyal overbought digabungkan menjadi satu confluence score, sehingga keputusan didasarkan pada konsensus dari multiple indicators.

#### Acceptance Criteria

1. WHEN all analyzers have produced their Signal_Results, THE Confluence_Scorer SHALL compute a weighted average of all available signals, producing a Confluence_Score between 0.0 and 1.0.
2. THE Confluence_Scorer SHALL use configurable weights for each signal: RSI overbought (default 0.25), EMA overextension (default 0.25), funding rate (default 0.20), bearish divergence (default 0.15), Bollinger Band (default 0.15).
3. IF a signal is marked as unavailable, THEN THE Confluence_Scorer SHALL exclude that signal and redistribute its weight proportionally among the remaining available signals.
4. THE Confluence_Scorer SHALL produce a score of 0.0 with status "no_data" when no signals are available.
5. FOR ANY valid inputs where each signal strength is in [0.0, 1.0] and all weights are non-negative, THE Confluence_Scorer SHALL produce a score in the range [0.0, 1.0] inclusive.
6. FOR ANY valid inputs where all signals are available, THE Confluence_Scorer SHALL produce a score satisfying: min(signal_strengths) <= score <= max(signal_strengths).
7. FOR ANY valid inputs, invoking the Confluence_Scorer twice with the same inputs SHALL produce bit-identical results.
8. THE Confluence_Scorer SHALL be implemented as a pure function that accepts Signal_Results and weight configuration as arguments and returns a Confluence_Score result without performing any I/O.

### Requirement 8: Alert dan Notifikasi

**User Story:** Sebagai operator bot, saya ingin menerima Telegram alert ketika confluence score melewati threshold, sehingga saya bisa mengambil tindakan (misalnya take profit atau reduce position).

#### Acceptance Criteria

1. WHEN the Confluence_Score for an asset exceeds the configurable alert threshold (default 0.65), THE Top_Detector SHALL send a Telegram notification containing: asset symbol, Confluence_Score (3 decimal places), contributing signal names with strengths, and action "POTENTIAL TOP".
2. THE Top_Detector SHALL implement notification deduplication per asset: only send one notification per threshold crossing event, reset when score drops below the exit threshold.
3. WHEN the Confluence_Score drops below the configurable exit threshold (default 0.30), THE Top_Detector SHALL reset the notification deduplication state for that asset.
4. IF Telegram credentials (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID) are not configured, THEN THE Top_Detector SHALL log a warning at startup and operate without notifications.
5. IF a Telegram notification fails to send (network error, HTTP error), THEN THE Top_Detector SHALL log a warning and continue normal operation without retry.

### Requirement 9: Scheduling dan Execution

**User Story:** Sebagai operator bot, saya ingin Top Detector berjalan otomatis pada boundary 4H UTC, sehingga evaluasi dilakukan secara konsisten dan tepat waktu.

#### Acceptance Criteria

1. THE Top_Detector SHALL run evaluation cycles on 4H UTC boundaries (00:00, 04:00, 08:00, 12:00, 16:00, 20:00 UTC).
2. WHEN the Top_Detector starts, THE Top_Detector SHALL calculate the time until the next 4H boundary and wait until that time before running the first evaluation.
3. THE Top_Detector SHALL support a single-tick mode (evaluate once and exit) for manual testing and cron-based scheduling.
4. THE Top_Detector SHALL support a continuous loop mode that sleeps between 4H boundaries and evaluates at each boundary.
5. IF an evaluation cycle takes longer than 120 seconds, THEN THE Top_Detector SHALL log a performance warning with the cycle duration.

### Requirement 10: State Persistence

**User Story:** Sebagai operator bot, saya ingin state detector disimpan per-asset ke file JSON, sehingga state tidak hilang saat restart dan notifikasi tidak duplikat.

#### Acceptance Criteria

1. THE Top_Detector SHALL persist state for each asset to a separate JSON file at `logs/top_detector_state_{symbol_lower}.json` (contoh: `logs/top_detector_state_btc.json`).
2. THE Top_Detector SHALL use atomic write pattern (write to temp file then rename) to prevent state corruption on crash or power failure.
3. WHEN the Top_Detector starts and a state file exists for an asset, THE Top_Detector SHALL load the persisted state and resume from the last known state.
4. IF a state file is missing or contains invalid JSON, THEN THE Top_Detector SHALL start with fresh state for that asset and log an informational message.
5. THE Detector_State SHALL contain: version (int), last_eval_timestamp (int or null), confluence_score (float), signal_active (dict of signal name to boolean), is_alert_active (boolean), last_notification_ts (int or null), and updated_at (ISO 8601 string).
6. FOR ANY valid Detector_State object, saving to JSON and loading back SHALL produce an equivalent state object with all fields preserved.

### Requirement 11: Konfigurasi via Environment Variables

**User Story:** Sebagai operator bot, saya ingin semua threshold dan parameter bisa dikonfigurasi via environment variables, sehingga saya bisa fine-tune detector tanpa mengubah kode.

#### Acceptance Criteria

1. THE Top_Detector SHALL load all configurable parameters from environment variables with the prefix TOP_ (contoh: TOP_CONFLUENCE_THRESHOLD, TOP_WEIGHT_RSI).
2. THE Top_Detector SHALL support the following configurable parameters: confluence_threshold (default 0.65), exit_threshold (default 0.30), weight per signal (5 weights), RSI thresholds per timeframe, EMA min/max threshold, funding rate threshold/extreme, divergence lookback, Bollinger Band period/stddev.
3. IF the exit_threshold is greater than or equal to the confluence_threshold, THEN THE Top_Detector SHALL exit with a non-zero code and an error message indicating the invalid threshold configuration.
4. IF any signal weight is negative, THEN THE Top_Detector SHALL exit with a non-zero code and an error message indicating the invalid weight.
5. IF all signal weights are zero, THEN THE Top_Detector SHALL exit with a non-zero code and an error message indicating that at least one weight must be greater than zero.
6. THE Top_Detector SHALL also read values from the .env file, with actual environment variables taking precedence over .env values.

### Requirement 12: Integrasi dengan Project Structure

**User Story:** Sebagai developer, saya ingin Top Detector mengikuti arsitektur yang sama dengan Bottom Detector, sehingga codebase tetap konsisten dan mudah di-maintain.

#### Acceptance Criteria

1. THE Top_Detector SHALL be implemented in the directory `src/top_detector/` following the same module layout as `src/bottom_detector/`: models.py, config.py, analyzers/ (subdirectory), scorer.py, state_store.py, detector.py, dan notifier.py.
2. THE Top_Detector SHALL reuse the existing Binance candle fetcher from `src/bottom_detector/fetchers/binance_candles.py` for fetching 4H candle data.
3. THE Top_Detector SHALL reuse the existing funding rate fetcher from `src/bottom_detector/fetchers/funding_rate.py` with the appropriate symbol parameter.
4. THE Top_Detector SHALL provide a CLI entry point at `src/top_detector_cli.py` with subcommands: tick (single evaluation), run (continuous loop), and status (print current state).
5. THE Top_Detector SHALL use pydantic-settings with the TOP_ prefix for configuration, following the same pattern as BottomDetectorSettings.
6. THE Top_Detector SHALL use the same Signal_Result dataclass format as the Bottom Detector for consistency across the codebase.

