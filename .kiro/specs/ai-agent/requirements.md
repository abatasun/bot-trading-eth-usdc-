# Requirements Document

## Introduction

Dokumen ini mendefinisikan requirements untuk Trading Decision Agent — sebuah "otak" AI yang menggabungkan semua sinyal trading yang sudah ada (Regime Detector, Bottom Detector, RSI Divergence, ML Classifier) menjadi satu keputusan trading terpadu (buy/sell/hold) dengan confidence scoring dan intelligent position sizing.

Saat ini, setiap strategi (swing accumulator, bottom detector, RSI divergence) beroperasi secara independen dengan logika keputusan masing-masing. Trading Decision Agent akan menjadi layer koordinasi di atas semua strategi, menghasilkan keputusan final yang mempertimbangkan seluruh konteks market secara holistik.

Agent ini beroperasi pada pair ETH/USDC di Base L2, menggunakan data dari multiple timeframe (1H, 4H) dan multiple signal sources.

## Glossary

- **Trading_Decision_Agent**: Komponen utama yang mengumpulkan sinyal dari semua sumber, menghitung composite score, dan menghasilkan keputusan trading final (buy/sell/hold) beserta parameter eksekusi.
- **Signal_Aggregator**: Sub-komponen yang mengumpulkan dan menormalisasi sinyal dari berbagai sumber (Regime Detector, Bottom Detector, RSI Divergence, ML Classifier) ke dalam format standar.
- **Composite_Score**: Nilai numerik (-1.0 sampai +1.0) yang merepresentasikan kekuatan sinyal gabungan. Nilai positif mengindikasikan buy opportunity, negatif mengindikasikan sell opportunity, mendekati nol mengindikasikan hold.
- **Decision_Output**: Struktur data hasil keputusan agent berisi: action (buy/sell/hold), confidence (0.0-1.0), recommended_size (persentase portfolio), reasoning (penjelasan keputusan), dan timestamp.
- **Signal_Source**: Sumber sinyal individual yang memberikan input ke agent: regime_detector, bottom_detector_multi, bottom_detector_macro, rsi_divergence, ml_classifier, dan price_action.
- **Position_Sizer**: Sub-komponen yang menentukan ukuran trade berdasarkan confidence level, current exposure, dan risk parameters.
- **Confidence_Threshold**: Batas minimum confidence score yang harus dicapai sebelum agent menghasilkan keputusan buy atau sell (configurable, default 0.6).
- **Signal_Weight**: Bobot relatif setiap signal source dalam perhitungan composite score (configurable, total harus = 1.0).
- **Trade_Journal**: Log historis semua keputusan agent beserta outcome-nya, digunakan untuk performance tracking dan learning.
- **Cooldown_Period**: Waktu minimum antar keputusan trading untuk mencegah overtrading (configurable per action type).
- **Multi_Timeframe_Confluence**: Kondisi di mana sinyal dari multiple timeframe (1H dan 4H) menunjukkan arah yang sama, meningkatkan confidence.

## Requirements

### Requirement 1: Signal Aggregation

**User Story:** Sebagai operator bot, saya ingin semua sinyal trading dikumpulkan dan dinormalisasi ke format standar, sehingga Trading Decision Agent bisa memproses semua informasi secara konsisten.

#### Acceptance Criteria

1. WHEN a new evaluation cycle starts, THE Signal_Aggregator SHALL collect the latest signal from each registered Signal_Source (regime_detector, bottom_detector_multi, bottom_detector_macro, rsi_divergence, ml_classifier, price_action) within a maximum collection time of 5 seconds.
2. THE Signal_Aggregator SHALL normalize each raw signal into a standardized format containing: source identifier (string), direction (bullish/bearish/neutral), strength (0.0 to 1.0), timeframe (string), and raw data (dictionary of source-specific values).
3. IF a Signal_Source fails to respond within 5 seconds or returns an error, THEN THE Signal_Aggregator SHALL mark that source as unavailable for the current cycle, use the last known valid signal from that source (if less than 1 hour old), and log a warning.
4. IF a Signal_Source has no valid signal (never responded or last signal older than 1 hour), THEN THE Signal_Aggregator SHALL exclude that source from the current cycle's composite score calculation and adjust remaining weights proportionally.
5. THE Signal_Aggregator SHALL support configurable Signal_Weight for each source, where weights are defined in a configuration file and the sum of all active source weights equals 1.0 after proportional adjustment for unavailable sources.
6. WHEN all Signal_Sources have been collected or timed out, THE Signal_Aggregator SHALL emit a consolidated signal bundle containing all normalized signals, their timestamps, and availability status.

### Requirement 2: Composite Score Calculation

**User Story:** Sebagai operator bot, saya ingin semua sinyal digabungkan menjadi satu composite score, sehingga keputusan trading didasarkan pada konsensus dari multiple indicators.

#### Acceptance Criteria

1. WHEN a consolidated signal bundle is received, THE Trading_Decision_Agent SHALL calculate a Composite_Score by computing the weighted sum of all available signal directions and strengths, producing a value between -1.0 (strong sell) and +1.0 (strong buy).
2. THE Trading_Decision_Agent SHALL apply Multi_Timeframe_Confluence by increasing the Composite_Score magnitude by 20% (multiplicative) when signals from both 1H and 4H timeframes agree in direction (both bullish or both bearish), capped at the -1.0 to +1.0 range.
3. WHEN the Regime Detector reports TRENDING_UP with confidence above 0.7, THE Trading_Decision_Agent SHALL apply a bullish bias of +0.1 to the Composite_Score (capped at +1.0).
4. WHEN the Regime Detector reports TRENDING_DOWN with confidence above 0.7, THE Trading_Decision_Agent SHALL apply a bearish bias of -0.1 to the Composite_Score (capped at -1.0).
5. IF more than half of the active Signal_Sources disagree in direction (some bullish, some bearish with strength above 0.5), THEN THE Trading_Decision_Agent SHALL reduce the absolute Composite_Score by 30% to reflect uncertainty.
6. THE Trading_Decision_Agent SHALL log the complete score breakdown (per-source contribution, confluence bonus, regime bias, conflict penalty) for every calculation cycle.

### Requirement 3: Trading Decision Generation

**User Story:** Sebagai operator bot, saya ingin agent menghasilkan keputusan trading yang jelas (buy/sell/hold) berdasarkan composite score, sehingga eksekusi trading bisa dilakukan secara konsisten.

#### Acceptance Criteria

1. WHEN the Composite_Score exceeds the positive Confidence_Threshold (default +0.6), THE Trading_Decision_Agent SHALL generate a Decision_Output with action "buy".
2. WHEN the Composite_Score is below the negative Confidence_Threshold (default -0.6), THE Trading_Decision_Agent SHALL generate a Decision_Output with action "sell".
3. WHEN the absolute value of the Composite_Score is below the Confidence_Threshold, THE Trading_Decision_Agent SHALL generate a Decision_Output with action "hold".
4. THE Decision_Output SHALL contain: action (buy/sell/hold), confidence (absolute value of Composite_Score, 0.0-1.0), recommended_size (percentage of available balance), reasoning (human-readable string explaining top contributing factors, max 500 characters), timestamp (UTC epoch seconds), and composite_score (raw value -1.0 to +1.0).
5. WHILE a Cooldown_Period is active for a specific action type, THE Trading_Decision_Agent SHALL suppress that action and output "hold" with reasoning indicating cooldown is active, regardless of the Composite_Score value.
6. THE Trading_Decision_Agent SHALL enforce a minimum Cooldown_Period of 1 hour between consecutive buy decisions and 2 hours between consecutive sell decisions (configurable).
7. IF the current ETH position is zero and the action is "sell", THEN THE Trading_Decision_Agent SHALL override the action to "hold" with reasoning indicating no position to sell.
8. IF the current USDC balance is below 10 USDC and the action is "buy", THEN THE Trading_Decision_Agent SHALL override the action to "hold" with reasoning indicating insufficient balance.

### Requirement 4: Intelligent Position Sizing

**User Story:** Sebagai operator bot, saya ingin ukuran trade ditentukan secara cerdas berdasarkan confidence dan kondisi market, sehingga risiko terkelola dengan baik.

#### Acceptance Criteria

1. WHEN a buy or sell decision is generated, THE Position_Sizer SHALL calculate the recommended trade size as a percentage of available balance, scaled linearly between a minimum size (default 5%) at the Confidence_Threshold and a maximum size (default 25%) at confidence 1.0.
2. WHILE the Regime Detector reports VOLATILE with confidence above 0.6, THE Position_Sizer SHALL reduce the calculated trade size by 30% to account for increased risk.
3. WHILE the Regime Detector reports TRENDING_UP with confidence above 0.7 and the action is "buy", THE Position_Sizer SHALL increase the calculated trade size by 20% (capped at maximum size) to capitalize on the trend.
4. THE Position_Sizer SHALL enforce an absolute maximum trade size of 30% of available balance regardless of confidence or regime adjustments.
5. THE Position_Sizer SHALL enforce an absolute minimum trade size of 10 USDC equivalent; IF the calculated size is below this minimum, THEN THE Trading_Decision_Agent SHALL override the action to "hold" with reasoning indicating trade size too small.
6. IF the current portfolio exposure (ETH value as percentage of total portfolio) exceeds 70%, THEN THE Position_Sizer SHALL reduce buy size by 50% and increase sell size by 25% to encourage rebalancing.
7. IF the current portfolio exposure is below 30%, THEN THE Position_Sizer SHALL increase buy size by 25% and reduce sell size by 50% to encourage accumulation.

### Requirement 5: Performance Tracking and Learning

**User Story:** Sebagai operator bot, saya ingin agent melacak performa setiap keputusan dan belajar dari hasilnya, sehingga kualitas keputusan meningkat seiring waktu.

#### Acceptance Criteria

1. WHEN a trade is executed based on a Decision_Output, THE Trade_Journal SHALL record: decision timestamp, action taken, entry price, trade size, composite score at decision time, individual signal values, regime at decision time, and a unique decision identifier.
2. WHEN a recorded trade reaches a 24-hour mark after execution, THE Trade_Journal SHALL calculate and record the outcome: price change percentage, unrealized P&L in USDC, and whether the decision was profitable (price moved in the predicted direction).
3. THE Trading_Decision_Agent SHALL maintain a rolling 30-day hit rate (percentage of profitable decisions) per Signal_Source, updated after each outcome is recorded.
4. WHEN a Signal_Source's 30-day hit rate drops below 40%, THE Trading_Decision_Agent SHALL reduce that source's effective weight by 50% and log a warning indicating the underperforming source.
5. WHEN a Signal_Source's 30-day hit rate exceeds 60%, THE Trading_Decision_Agent SHALL increase that source's effective weight by 25% (capped at 2x the configured base weight) and log the improvement.
6. THE Trade_Journal SHALL be stored as an append-only CSV file at `logs/trade_journal.csv` with atomic writes (write to temp file then rename) to prevent corruption.
7. THE Trading_Decision_Agent SHALL expose a performance summary containing: total decisions (buy/sell/hold counts), hit rate per source, overall hit rate, average confidence of winning vs losing trades, and best/worst performing signal source, accessible via a function call.

### Requirement 6: Configuration and Tuning

**User Story:** Sebagai operator bot, saya ingin semua parameter agent bisa dikonfigurasi tanpa mengubah kode, sehingga saya bisa fine-tune perilaku agent berdasarkan observasi.

#### Acceptance Criteria

1. THE Trading_Decision_Agent SHALL load all configurable parameters from a JSON configuration file at `config/ai_agent_config.json` on startup.
2. THE configuration file SHALL contain: signal weights per source, confidence thresholds (buy and sell), cooldown periods (buy and sell), position sizing parameters (min size, max size, scaling factor), regime adjustment multipliers, and confluence bonus percentage.
3. WHEN the configuration file is modified, THE Trading_Decision_Agent SHALL detect the change within 60 seconds and reload the configuration without requiring a restart.
4. IF the configuration file contains invalid values (weights not summing to 1.0, thresholds outside 0.0-1.0 range, negative cooldown), THEN THE Trading_Decision_Agent SHALL reject the new configuration, continue using the previous valid configuration, and log an error describing the validation failure.
5. IF the configuration file does not exist on startup, THEN THE Trading_Decision_Agent SHALL create it with default values and log an informational message.
6. THE Trading_Decision_Agent SHALL log every configuration change with the previous and new values for audit purposes.

### Requirement 7: Integration with Existing Strategies

**User Story:** Sebagai operator bot, saya ingin Trading Decision Agent terintegrasi dengan strategi yang sudah ada (swing accumulator, bottom detector) tanpa mengganggu operasi mereka, sehingga agent bisa beroperasi sebagai layer tambahan.

#### Acceptance Criteria

1. THE Trading_Decision_Agent SHALL operate as an independent process that reads signals from existing strategy state files (accumulator_state.json, bottom_detector_state.json) without modifying them.
2. WHEN the Trading_Decision_Agent generates a buy or sell decision, THE Trading_Decision_Agent SHALL write the Decision_Output to `logs/ai_agent_decision.json` for consumption by the execution layer.
3. THE Trading_Decision_Agent SHALL support two execution modes configurable via the `AI_AGENT_MODE` environment variable: "advisory" (only log decisions, no execution) and "active" (forward decisions to execution layer).
4. WHILE AI_AGENT_MODE is set to "advisory", THE Trading_Decision_Agent SHALL log all decisions and send Telegram notifications for buy/sell decisions with confidence above 0.8, without triggering any trade execution.
5. WHILE AI_AGENT_MODE is set to "active", THE Trading_Decision_Agent SHALL forward buy/sell decisions to the existing swap execution module and confirm execution status.
6. THE Trading_Decision_Agent SHALL run its evaluation cycle at a configurable interval (default every 15 minutes) aligned with candle close times.
7. IF the existing emergency stop mechanism is active (emergency_stopped flag in state files), THEN THE Trading_Decision_Agent SHALL immediately halt all decision-making and output "hold" with reasoning indicating emergency stop is active.
8. THE Trading_Decision_Agent SHALL expose a CLI command (`python -m src.ai_agent.decision_cli status`) that prints the current agent state: last decision, current composite score, signal availability, and configuration summary.

### Requirement 8: Observability and Alerts

**User Story:** Sebagai operator bot, saya ingin monitoring real-time dari Trading Decision Agent, sehingga saya bisa memantau keputusan dan performa agent.

#### Acceptance Criteria

1. WHEN the Trading_Decision_Agent generates a buy or sell decision with confidence above 0.7, THE Trading_Decision_Agent SHALL send a Telegram notification containing: action, confidence percentage, recommended size, top 3 contributing signals, and current ETH price.
2. THE Trading_Decision_Agent SHALL write a structured log entry for every evaluation cycle to `logs/ai_agent_log.jsonl` containing: timestamp, all signal values, composite score, decision, and reasoning.
3. IF the Trading_Decision_Agent encounters 3 consecutive evaluation cycles where all Signal_Sources are unavailable, THEN THE Trading_Decision_Agent SHALL send a critical Telegram alert indicating signal feed failure and pause evaluation until at least one source recovers.
4. THE Trading_Decision_Agent SHALL track and log the following metrics every hour: decisions made (buy/sell/hold counts), average composite score, signal availability percentage per source, and average evaluation cycle duration in milliseconds.
5. WHEN the Trading_Decision_Agent starts or restarts, THE Trading_Decision_Agent SHALL send a Telegram notification indicating startup with the loaded configuration summary (mode, thresholds, active sources).
6. IF an evaluation cycle takes longer than 30 seconds to complete, THEN THE Trading_Decision_Agent SHALL log a performance warning with the cycle duration and the slowest Signal_Source.
