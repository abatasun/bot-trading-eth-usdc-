# Requirements Document

## Introduction

Dokumen ini mendefinisikan requirements untuk Backtesting Engine — komponen yang memungkinkan evaluasi performa Top Detector dan Bottom Detector terhadap data historis. Engine ini menjalankan detector yang sudah ada (pure function analyzers) pada historical candle data secara sliding window, mencatat kapan alert akan ter-trigger, dan mengukur akurasi prediksi.

Saat ini, kedua detector (Top dan Bottom) sudah berjalan secara live pada 4H boundary. Namun belum ada cara untuk mengevaluasi apakah konfigurasi (threshold, weights) yang digunakan sudah optimal. Backtesting Engine menyelesaikan masalah ini dengan:
1. Mendownload historical data dari Binance (candles + funding rates)
2. Menjalankan detector pada data historis secara sliding window
3. Mengukur performa (accuracy, false positive rate, return setelah alert)
4. Mendukung parameter sweep untuk menemukan konfigurasi optimal

Engine ini me-reuse analyzer pure functions yang sudah ada secara langsung — tidak ada duplikasi logika. Semua analyzer di Top Detector dan Bottom Detector adalah pure functions (no I/O), sehingga ideal untuk backtesting.

## Glossary

- **Backtesting_Engine**: Komponen utama yang mengorkestrasi proses backtesting — mulai dari loading data historis, menjalankan detector secara sliding window, hingga menghitung performance metrics.
- **Historical_Data_Downloader**: Modul yang mendownload dan menyimpan historical candle data (4H OHLCV) dan funding rate data dari Binance API ke file CSV lokal.
- **Sliding_Window_Runner**: Komponen yang menjalankan detector pada data historis dengan cara menggeser window maju satu candle per step, mensimulasikan evaluasi real-time.
- **Alert_Event**: Record yang mencatat kapan alert ter-trigger (entry) dan kapan alert di-reset (exit) berdasarkan hysteresis thresholds, beserta harga pada saat itu.
- **Performance_Metrics**: Kumpulan metrik yang mengukur kualitas prediksi detector: accuracy, false positive rate, average return, dan max drawdown setelah alert.
- **Parameter_Sweep**: Proses menjalankan backtest berulang kali dengan kombinasi parameter berbeda (thresholds, weights) untuk menemukan konfigurasi optimal.
- **Backtest_Result**: Struktur data yang berisi semua output dari satu backtest run: daftar Alert_Events, Performance_Metrics, dan konfigurasi yang digunakan.
- **Asset_List**: Daftar 11 altcoin yang didukung: ETH, BTC, SOL, XRP, DOGE, XLM, AVAX, NEAR, SUI, LTC, TRX.
- **Lookforward_Window**: Periode setelah alert trigger yang digunakan untuk mengukur apakah prediksi benar (default 24 jam / 6 candles 4H).
- **Top_Detector**: Detector yang mendeteksi kondisi overbought — alert benar jika harga turun setelah trigger.
- **Bottom_Detector**: Detector yang mendeteksi kondisi oversold — alert benar jika harga naik setelah trigger.
- **Sweep_Grid**: Kumpulan kombinasi parameter yang akan diuji dalam parameter sweep, didefinisikan sebagai ranges untuk setiap parameter.
- **CLI_Interface**: Command-line interface dengan subcommands untuk mengoperasikan backtesting engine.

## Requirements

### Requirement 1: Historical Data Download — Candles

**User Story:** Sebagai operator bot, saya ingin mendownload historical 4H candle data dari Binance untuk semua 11 asset, sehingga saya memiliki dataset untuk backtesting.

#### Acceptance Criteria

1. WHEN the download command is invoked with a date range, THE Historical_Data_Downloader SHALL fetch 4H OHLCV candle data from Binance spot API for each specified asset using the trading pair format {SYMBOL}USDT, handling API pagination (max 1000 candles per request) by making sequential requests until the full date range is covered.
2. THE Historical_Data_Downloader SHALL support configurable start date and end date parameters in ISO 8601 format (YYYY-MM-DD), where end date defaults to today if not specified.
3. IF the provided start date is after the end date or either date is not a valid ISO 8601 date, THEN THE Historical_Data_Downloader SHALL exit with a non-zero code and an error message indicating the invalid parameter.
4. THE Historical_Data_Downloader SHALL save downloaded candle data to CSV files at `data/backtest/{symbol_lower}_4h.csv` with columns: timestamp (Unix milliseconds as integer), open, high, low, close, volume (decimal values preserving source precision).
5. WHEN the target CSV file already exists and contains data, THE Historical_Data_Downloader SHALL only fetch candles newer than the last timestamp in the file (incremental download).
6. IF the Binance API returns an error or rate limit response, THEN THE Historical_Data_Downloader SHALL retry with exponential backoff (max 3 retries, initial delay 1 second) before logging an error and continuing to the next asset.
7. THE Historical_Data_Downloader SHALL download data for all assets in the Asset_List concurrently using asyncio, with a configurable concurrency limit (default 3) to respect API rate limits.
8. WHEN download completes for an asset, THE Historical_Data_Downloader SHALL log the number of candles downloaded and the date range covered.
9. IF the Binance API returns zero candles for an asset within the specified date range, THEN THE Historical_Data_Downloader SHALL log a warning indicating no data is available for that asset and continue to the next asset without creating or modifying the CSV file.

### Requirement 2: Historical Data Download — Funding Rates

**User Story:** Sebagai operator bot, saya ingin mendownload historical funding rate data dari Binance Futures, sehingga sinyal funding rate bisa digunakan dalam backtesting.

#### Acceptance Criteria

1. WHEN the download command is invoked, THE Historical_Data_Downloader SHALL fetch funding rate data from Binance Futures API for each specified asset using the perpetual contract format {SYMBOL}USDT.
2. THE Historical_Data_Downloader SHALL save funding rate data to CSV files at `data/backtest/{symbol_lower}_funding.csv` with columns: timestamp, funding_rate, mark_price.
3. WHEN the target funding rate CSV file already exists, THE Historical_Data_Downloader SHALL only fetch entries newer than the last timestamp in the file (incremental download).
4. THE Historical_Data_Downloader SHALL handle the Binance Futures funding rate API pagination (max 1000 entries per request) by making sequential requests until the full date range is covered.
5. IF funding rate data is unavailable for an asset (delisted or no futures contract), THEN THE Historical_Data_Downloader SHALL log a warning and continue without that asset's funding data.

### Requirement 3: Sliding Window Backtest Execution

**User Story:** Sebagai operator bot, saya ingin menjalankan detector pada data historis secara sliding window, sehingga saya bisa melihat kapan alert akan ter-trigger di masa lalu.

#### Acceptance Criteria

1. WHEN the run command is invoked, THE Sliding_Window_Runner SHALL load historical candle data dan funding rate data dari CSV files untuk asset yang ditentukan, menggunakan path format `data/backtest/{symbol_lower}_4h.csv` untuk candles dan `data/backtest/{symbol_lower}_funding.csv` untuk funding rates.
2. THE Sliding_Window_Runner SHALL menjalankan detector (Top atau Bottom, sesuai pilihan user) pada setiap candle secara sequential, menggeser window maju satu candle per step, dimulai dari candle index ke-N (dimana N = minimum warmup bars) hingga candle terakhir dalam dataset.
3. THE Sliding_Window_Runner SHALL menyediakan minimum candle history yang dibutuhkan detector sebelum memulai evaluasi (minimum 60 bars untuk Top Detector, 100 bars untuk Bottom Detector).
4. THE Sliding_Window_Runner SHALL memanggil analyzer pure functions yang sudah ada secara langsung dari `src/top_detector/` dan `src/bottom_detector/` tanpa duplikasi logika.
5. WHEN the confluence score crosses above the entry threshold (detector's configured confluence_threshold, default 0.65) dan pada step sebelumnya score berada di bawah atau sama dengan threshold, THE Sliding_Window_Runner SHALL record an Alert_Event with: timestamp, asset symbol, confluence score, signal strengths per analyzer, dan close price pada saat trigger.
6. WHEN the confluence score drops below the exit threshold (detector's configured exit_threshold, default 0.30) setelah alert aktif, THE Sliding_Window_Runner SHALL record the exit timestamp dan close price pada saat exit, melengkapi Alert_Event yang sedang aktif.
7. THE Sliding_Window_Runner SHALL support running backtest untuk single asset atau multiple assets secara sequential.
8. FOR ANY given historical dataset dan configuration, running the Sliding_Window_Runner twice SHALL produce identical Alert_Events (deterministic output).
9. IF candle CSV file tidak ditemukan atau kosong untuk asset yang diminta, THEN THE Sliding_Window_Runner SHALL log an error message indicating the missing asset dan skip asset tersebut tanpa menghentikan eksekusi asset lainnya.
10. IF funding rate CSV file tidak tersedia untuk suatu asset tetapi candle data tersedia, THEN THE Sliding_Window_Runner SHALL proceed dengan menjalankan backtest tanpa funding rate signal (signal tersebut di-exclude dari confluence scoring via weight redistribution yang sudah ada di scorer).

### Requirement 4: Performance Metrics Calculation

**User Story:** Sebagai operator bot, saya ingin mengukur performa prediksi detector, sehingga saya tahu apakah alert yang dihasilkan akurat dan profitable.

#### Acceptance Criteria

1. WHEN a backtest run completes with one or more Alert_Events, THE Backtesting_Engine SHALL compute the following Performance_Metrics: total alerts triggered, accuracy rate (percentage), false positive rate (percentage), average return after alert (percentage), median return after alert (percentage), max drawdown after alert (percentage), dan average alert duration (in number of 4H candles from entry timestamp to exit timestamp).
2. THE Backtesting_Engine SHALL define accuracy untuk Top Detector sebagai: persentase alert dimana harga turun minimal sebesar accuracy threshold (default 2%) dalam Lookforward_Window setelah alert trigger.
3. THE Backtesting_Engine SHALL define accuracy untuk Bottom Detector sebagai: persentase alert dimana harga naik minimal sebesar accuracy threshold (default 2%) dalam Lookforward_Window setelah alert trigger.
4. THE Backtesting_Engine SHALL compute average return sebagai: rata-rata persentase perubahan harga dari alert trigger price ke harga pada akhir Lookforward_Window, dihitung sebagai ((end_price - trigger_price) / trigger_price) * 100 untuk Bottom Detector dan ((trigger_price - end_price) / trigger_price) * 100 untuk Top Detector.
5. THE Backtesting_Engine SHALL compute max drawdown after alert sebagai: maximum adverse price movement dalam Lookforward_Window setelah alert trigger, dimana adverse movement adalah kenaikan harga tertinggi dari trigger price untuk Top Detector dan penurunan harga terbesar dari trigger price untuk Bottom Detector, dinyatakan sebagai persentase.
6. THE Backtesting_Engine SHALL support configurable Lookforward_Window dengan range 1 sampai 30 candles (default 6 candles 4H = 24 jam) dan configurable accuracy threshold dengan range 0.1% sampai 20.0% (default 2%).
7. THE Backtesting_Engine SHALL compute false positive rate sebagai: persentase alert dimana harga bergerak berlawanan dengan prediksi (naik untuk Top Detector, turun untuk Bottom Detector) lebih dari accuracy threshold dalam Lookforward_Window.
8. IF a backtest run completes with zero Alert_Events, THEN THE Backtesting_Engine SHALL return Performance_Metrics dengan total alerts = 0 dan semua rate/return metrics di-set ke None (not computed).
9. IF an Alert_Event memiliki kurang dari Lookforward_Window candles tersisa dalam dataset setelah trigger timestamp, THEN THE Backtesting_Engine SHALL exclude alert tersebut dari perhitungan accuracy, return, dan drawdown metrics, dan log jumlah excluded alerts.
10. FOR ANY valid list of Alert_Events dan price data, THE Performance_Metrics calculation SHALL be implemented as a pure function tanpa I/O.

### Requirement 5: Parameter Sweep

**User Story:** Sebagai operator bot, saya ingin menguji berbagai kombinasi parameter (thresholds, weights), sehingga saya bisa menemukan konfigurasi optimal untuk setiap asset.

#### Acceptance Criteria

1. WHEN the sweep command is invoked, THE Parameter_Sweep SHALL generate all combinations from the Sweep_Grid, validate each combination, and run backtest iterations only for valid combinations, up to a maximum of 50,000 total combinations.
2. IF the Sweep_Grid produces more than 50,000 total combinations, THEN THE Parameter_Sweep SHALL reject the sweep with an error message indicating the combination count and the maximum allowed limit.
3. THE Parameter_Sweep SHALL support sweep pada parameter berikut: confluence_threshold (range 0.0 to 1.0, step defined by user), exit_threshold (range 0.0 to 1.0, step defined by user), dan individual signal weights (range 0.0 to 5.0 per weight, step defined by user).
4. THE Parameter_Sweep SHALL validate bahwa setiap kombinasi parameter memenuhi constraint: exit_threshold < confluence_threshold, semua weights >= 0, dan minimal satu weight > 0.
5. THE Parameter_Sweep SHALL skip kombinasi parameter yang tidak valid tanpa error, dan log jumlah kombinasi yang di-skip ke stdout.
6. IF all combinations in the Sweep_Grid are invalid, THEN THE Parameter_Sweep SHALL exit with a non-zero code and an error message indicating that zero valid combinations were found along with the total skipped count.
7. WHEN all sweep iterations complete, THE Parameter_Sweep SHALL rank results berdasarkan configurable optimization target dan output top-N results (default N=10), with ties broken by lowest average max drawdown, then by alphabetical asset symbol.
8. THE Parameter_Sweep SHALL support the following optimization targets: accuracy_rate (default), average_return, median_return, dan false_positive_rate (ascending — lower is better).
9. THE Parameter_Sweep SHALL output progress indicator yang menunjukkan: current iteration / total iterations dan estimated time remaining, updated at minimum every 5 seconds or after each iteration completes (whichever is less frequent).
10. THE Parameter_Sweep SHALL support parallel execution of sweep iterations menggunakan multiprocessing with configurable worker count (default: CPU count - 1, minimum: 1, maximum: 32).
11. THE Parameter_Sweep SHALL produce identical rankings when run twice with the same Sweep_Grid and historical dataset (deterministic).

### Requirement 6: Output dan Reporting

**User Story:** Sebagai operator bot, saya ingin hasil backtest ditampilkan sebagai formatted table dan bisa di-export ke CSV, sehingga saya bisa menganalisis hasil dengan mudah.

#### Acceptance Criteria

1. WHEN a backtest run completes, THE Backtesting_Engine SHALL display a summary table di terminal menggunakan ASCII-formatted columns yang berisi: asset symbol, total alerts, accuracy rate (%), average return (%), max drawdown (%), dan average alert duration (in candles).
2. WHEN the --output CLI flag is provided or CSV export is enabled in configuration, THE Backtesting_Engine SHALL write results to a CSV file at the specified path (default: `data/backtest/results_{timestamp}.csv` where timestamp format is YYYYMMDD_HHMMSS), creating the output directory if it does not exist.
3. WHEN the report command is invoked, THE Backtesting_Engine SHALL generate a summary report yang mencakup: per-asset metrics, overall metrics (aggregated across all assets using alert-count-weighted averages), dan top-1 best performing asset dan top-1 worst performing asset ranked by accuracy rate.
4. THE Backtesting_Engine SHALL format numerical values secara konsisten: percentages dengan 2 decimal places, confluence scores dengan 3 decimal places, dan prices dengan 2 decimal places.
5. WHEN parameter sweep results are available, THE Backtesting_Engine SHALL include a comparison table showing top-N parameter configurations ranked by optimization target.
6. WHEN a backtest run completes, THE Backtesting_Engine SHALL output alert event details ke CSV file terpisah (`data/backtest/alerts_{timestamp}.csv`) dengan columns: timestamp, asset, direction (top/bottom), confluence_score, signal_strengths, entry_price, exit_price, return_pct, dan lookforward_return_pct.
7. IF a backtest run completes with zero alerts detected, THEN THE Backtesting_Engine SHALL display a message indicating no alerts were triggered for the given configuration and date range, and SHALL write an empty CSV (headers only) if CSV output is enabled.
8. IF the configured output directory does not exist, THEN THE Backtesting_Engine SHALL create the directory (including parent directories) before writing output files.

### Requirement 7: CLI Interface

**User Story:** Sebagai operator bot, saya ingin CLI interface dengan subcommands yang jelas, sehingga saya bisa menjalankan setiap tahap backtesting secara terpisah atau bersamaan.

#### Acceptance Criteria

1. THE CLI_Interface SHALL provide the following subcommands: `download` (fetch historical data), `run` (execute backtest), `sweep` (parameter optimization), dan `report` (generate summary).
2. WHEN the `download` subcommand is invoked, THE CLI_Interface SHALL accept parameters: --start-date (required), --end-date (default: today), --assets (default: all 11), dan --concurrency (default: 3).
3. WHEN the `run` subcommand is invoked, THE CLI_Interface SHALL accept parameters: --detector (required, choices: top/bottom), --assets (default: all), --start-date (optional, default: earliest available data), --end-date (optional, default: latest available data), --lookforward (default: 24h), dan --output (optional CSV path).
4. WHEN the `sweep` subcommand is invoked, THE CLI_Interface SHALL accept parameters: --detector (required), --assets (default: all), --threshold-range (format: start:end:step), --weight-range (format: start:end:step), --workers (default: CPU-1), dan --top-n (default: 10).
5. WHEN the `report` subcommand is invoked, THE CLI_Interface SHALL accept parameters: --results-dir (default: data/backtest/), dan --format (choices: table/csv, default: table).
6. THE CLI_Interface SHALL be implemented as entry point at `src/backtest_cli.py` using argparse or click, consistent with existing CLI patterns in the project.
7. IF required parameters are missing, THEN THE CLI_Interface SHALL display a helpful error message with usage examples.
8. THE CLI_Interface SHALL display a progress bar during long-running operations (download, run, sweep) using tqdm or similar library.

### Requirement 8: Data Integrity dan Validation

**User Story:** Sebagai operator bot, saya ingin data historis divalidasi sebelum digunakan untuk backtesting, sehingga hasil backtest tidak terkontaminasi oleh data yang corrupt atau incomplete.

#### Acceptance Criteria

1. WHEN loading candle data from CSV, THE Backtesting_Engine SHALL validate bahwa: timestamps monotonically increasing, no duplicate timestamps, dan semua OHLCV values are positive numbers.
2. IF candle data contains gaps larger than 2x the expected interval (8 hours for 4H candles), THEN THE Backtesting_Engine SHALL log a warning indicating the gap location dan size.
3. THE Backtesting_Engine SHALL validate bahwa OHLCV data memenuhi constraint: low <= open <= high, low <= close <= high, dan volume >= 0.
4. IF candle data fails validation (non-monotonic timestamps atau negative values), THEN THE Backtesting_Engine SHALL reject the dataset dengan descriptive error message dan exit tanpa running backtest.
5. WHEN loading funding rate data, THE Backtesting_Engine SHALL validate bahwa timestamps are monotonically increasing dan funding_rate values are within reasonable bounds (-0.1 to 0.1).
6. FOR ANY valid CSV file, loading dan parsing SHALL produce consistent in-memory representation regardless of platform (Windows/Linux line endings handled correctly).

### Requirement 9: Reuse Existing Analyzers

**User Story:** Sebagai developer, saya ingin backtesting engine menggunakan analyzer functions yang sudah ada secara langsung, sehingga tidak ada duplikasi logika dan hasil backtest konsisten dengan live detection.

#### Acceptance Criteria

1. THE Backtesting_Engine SHALL import dan invoke analyzer pure functions langsung dari `src/top_detector/analyzers/` dan `src/bottom_detector/analyzers/` tanpa modifikasi atau wrapping yang mengubah behavior.
2. THE Backtesting_Engine SHALL import dan invoke scorer pure functions langsung dari `src/top_detector/scorer.py` dan `src/bottom_detector/scorer.py`.
3. THE Backtesting_Engine SHALL construct input data (candle lists, funding rate entries) dalam format yang identik dengan yang digunakan oleh live detector (list of dicts untuk candles, list of FundingRateEntry untuk funding rates).
4. FOR ANY given candle window dan configuration, THE Backtesting_Engine SHALL produce confluence score yang identik dengan yang akan dihasilkan oleh live detector pada data yang sama.
5. THE Backtesting_Engine SHALL NOT duplicate atau re-implement logika yang sudah ada di analyzer modules — semua signal computation harus melalui existing pure functions.
6. IF an analyzer module is updated (bug fix atau improvement), THEN THE Backtesting_Engine SHALL automatically use the updated logic tanpa perubahan pada backtesting code.

### Requirement 10: Konfigurasi Backtesting Engine

**User Story:** Sebagai operator bot, saya ingin parameter backtesting bisa dikonfigurasi via environment variables dan CLI arguments, sehingga saya bisa menyesuaikan behavior tanpa mengubah kode.

#### Acceptance Criteria

1. THE Backtesting_Engine SHALL load default configuration dari environment variables dengan prefix BACKTEST_ (contoh: BACKTEST_LOOKFORWARD_HOURS, BACKTEST_ACCURACY_THRESHOLD).
2. THE Backtesting_Engine SHALL support the following configurable parameters: lookforward_hours (default 24), accuracy_threshold_pct (default 2.0), max_concurrent_downloads (default 3), dan sweep_workers (default CPU-1).
3. WHEN CLI arguments are provided, THE Backtesting_Engine SHALL use CLI arguments yang override environment variable defaults.
4. THE Backtesting_Engine SHALL use pydantic-settings untuk configuration management, consistent dengan pattern yang digunakan oleh Top Detector dan Bottom Detector.
5. IF an invalid configuration value is provided (negative lookforward, zero accuracy threshold), THEN THE Backtesting_Engine SHALL exit with a non-zero code dan descriptive error message.
6. THE Backtesting_Engine SHALL also read values from the .env file, with actual environment variables taking precedence over .env values.
