# Requirements Document

## Introduction

Fitur ini menyediakan eksperimen perbandingan apples-to-apples antara strategi
Swing Bot yang sudah ada (timeframe 1H baseline) dengan varian "scalping" yang
menerapkan logic policy yang sama persis pada candle TF lebih kecil (1m, 5m,
15m). Tujuannya adalah menjawab pertanyaan: "apakah strategi swing bot yang
dirancang untuk akumulasi ETH masih menambah ETH bila dipindah ke TF lebih
pendek dengan data, modal, dan cost model yang identik?"

Komparasi dilakukan dengan menjaga semua faktor non-TF konstan (fairness
invariants): policy parameters, modal awal, cost model, periode data, trend
filter 4H, dan random seed. Output berupa tabel metrik (final ETH, ETH growth
%, jumlah trades, max drawdown, total fees, win rate, profit factor) per TF
plus interpretasi/verdict per TF dan disimpan ke `logs/` untuk audit.

Engine backtest (`src/accumulator_swing/backtest.run_backtest`) di-reuse apa
adanya — tidak ada penulisan ulang policy atau accounting. Modul ini hanya
menambahkan: (a) loader candle multi-TF, (b) optimisasi binary-search untuk
slice 4H/BTC supaya 1m (~525k bar) tetap praktis, (c) reporter perbandingan,
(d) CLI runner.

## Glossary

- **Swing_Bot**: Strategi accumulator ETH yang sudah ada di
  `src/accumulator_swing/policy.py`, dengan filter trend pada 4H dan eksekusi
  pada bar 1H di mode baseline.
- **Comparator**: Modul baru yang dibuat oleh fitur ini, bertugas menjalankan
  Swing_Bot logic pada beberapa TF sekaligus dan menghasilkan report.
- **TF (Timeframe)**: Interval candle pada data eksekusi. Nilai yang
  didukung: `1m`, `5m`, `15m`, `1h`.
- **Trend_Filter_4H**: Filter regime jangka panjang yang membaca candle 4H
  ETH untuk mengklasifikasikan bullish/bearish. Sumber: `eth_4h_4y.csv`.
- **Backtest_Engine**: Fungsi `run_backtest` di
  `src/accumulator_swing/backtest.py` yang menerima list candle eksekusi,
  list candle 4H, modal awal, `SwingPolicyConfig`, dan `CostModel`.
- **Comparison_Run**: Satu eksekusi Comparator yang menjalankan satu set TF
  pada satu periode data dan menghasilkan satu report.
- **Fairness_Invariants**: Set parameter yang HARUS identik antar TF dalam
  satu Comparison_Run: policy config, modal awal (ETH+USDC), cost model,
  trend filter 4H, periode kalender data (start/end timestamp), warmup_bars
  (relatif terhadap TF), random seed. Lihat Requirement 5.
- **Period_Window**: Rentang kalender (start_ts, end_ts) yang dipakai untuk
  filter candle eksekusi. Default = 1 tahun terakhir dari data 1H.
- **Comparison_Report**: Output akhir, berisi tabel metrik per TF dan blok
  insight tekstual.
- **Bar**: Satu candle (open, high, low, close, volume, ts).
- **No_Lookahead_Property**: Properti korektness — pada bar dengan timestamp
  T, policy hanya melihat data dengan ts <= T (untuk semua source: candle
  eksekusi, candle 4H, candle BTC bila aktif).
- **Determinism_Property**: Properti korektness — Comparison_Run dengan
  input identik (data, config, modal) menghasilkan metrik numerik yang
  identik bit-per-bit.
- **Run_Manifest**: Metadata Comparison_Run (timestamp, config snapshot,
  data file paths, file size, row counts, git commit bila tersedia) yang
  ditulis berdampingan dengan report untuk reproducibility.
- **Verdict**: Klasifikasi tekstual transferability strategi pada TF
  tertentu, mengikuti rubrik `SwingBacktestResult._verdict()` plus tag
  perbandingan vs baseline 1H.

## Requirements

### Requirement 1: Reuse Backtest Engine Tanpa Modifikasi

**User Story:** Sebagai developer, saya ingin Comparator memakai
`run_backtest` yang sudah ada apa adanya, sehingga semua perbaikan akuntansi
yang ada di engine (round-trip matching, fee handling, equity curve) tetap
berlaku dan saya tidak duplikasi logika.

#### Acceptance Criteria

1. THE Comparator SHALL memanggil `src.accumulator_swing.backtest.run_backtest`
   sebagai satu-satunya entry point untuk eksekusi backtest per TF.
2. THE Comparator SHALL TIDAK mendefinisikan ulang fungsi accounting (PnL,
   round-trip, fee, drawdown, equity curve) di luar `run_backtest`.
3. THE Comparator SHALL meneruskan instance `SwingPolicyConfig` yang sama
   ke setiap pemanggilan `run_backtest` dalam satu Comparison_Run.
4. THE Comparator SHALL meneruskan instance `CostModel` yang sama ke
   setiap pemanggilan `run_backtest` dalam satu Comparison_Run.
5. WHERE optimisasi binary-search untuk `_slice_4h_upto` / `_slice_btc_upto`
   diperlukan untuk performa pada TF 1m, THE Comparator SHALL menggantinya
   melalui mekanisme yang reversible (mis. monkey-patch di modul comparator
   saja) tanpa memodifikasi file `src/accumulator_swing/backtest.py`.
6. IF `run_backtest` mengembalikan exception untuk TF tertentu, THEN THE
   Comparator SHALL mencatat error tersebut, melanjutkan TF berikutnya, dan
   menandai TF gagal di Comparison_Report.

### Requirement 2: Multi-Timeframe Data Loading

**User Story:** Sebagai user, saya ingin Comparator memuat candle dari
file CSV yang sudah ada di `logs/data/` untuk setiap TF, sehingga saya tidak
perlu menyiapkan data baru atau melakukan resample manual.

#### Acceptance Criteria

1. THE Comparator SHALL memuat candle eksekusi dari path berikut sesuai TF:
   `1m` → `logs/data/eth_1m_1y.csv`, `5m` → `logs/data/eth_5m_1y.csv`,
   `15m` → `logs/data/eth_15m_1y.csv`, `1h` → `logs/data/eth_1h_4y.csv`.
2. THE Comparator SHALL memuat candle Trend_Filter_4H dari
   `logs/data/eth_4h_4y.csv` untuk semua TF dalam satu Comparison_Run.
3. WHEN candle dimuat dari CSV, THE Comparator SHALL mengurutkannya secara
   ascending berdasarkan `ts` dan menghapus duplikat `ts`.
4. WHEN sebuah baris CSV gagal di-parse menjadi `Candle` (kolom hilang
   atau nilai bukan angka), THE Comparator SHALL melewatkan baris tersebut
   dan melanjutkan tanpa menghentikan loading.
5. IF file data untuk TF yang diminta tidak ada di disk, THEN THE
   Comparator SHALL menghasilkan error eksplisit yang menyebut path file
   yang hilang dan TF yang terdampak, lalu keluar dengan exit code non-nol.
6. WHEN TF eksekusi adalah `1h` dan periode default `1 tahun` aktif, THE
   Comparator SHALL mengambil 8760 bar terakhir dari `eth_1h_4y.csv`
   sebagai slice 1 tahun.
7. WHEN periode default `1 tahun` aktif untuk Trend_Filter_4H, THE
   Comparator SHALL mengambil 2190 bar terakhir dari `eth_4h_4y.csv`.

### Requirement 3: Period Window Alignment

**User Story:** Sebagai analyst, saya ingin semua TF dalam satu run
memakai jendela kalender yang sama (start dan end timestamp), sehingga
perbandingan tidak terkontaminasi oleh perbedaan periode data.

#### Acceptance Criteria

1. THE Comparator SHALL menerima parameter `period_window` berupa pasangan
   `(start_ts, end_ts)` dalam satuan detik unix UTC.
2. WHEN `period_window` tidak diberikan, THE Comparator SHALL memakai
   default 1 tahun terakhir berdasarkan timestamp terakhir dari
   `eth_1h_4y.csv`.
3. WHEN `period_window` aktif, THE Comparator SHALL memfilter setiap list
   candle eksekusi sehingga hanya bar dengan `start_ts <= ts <= end_ts`
   yang dipakai oleh `run_backtest`.
4. WHEN `period_window` aktif, THE Comparator SHALL memfilter list candle
   Trend_Filter_4H dengan rentang `[start_ts - 4h_warmup_seconds, end_ts]`
   agar EMA200 4H valid pada bar pertama eksekusi.
5. IF jumlah bar eksekusi pada salah satu TF setelah filter periode kurang
   dari `warmup_bars + 1`, THEN THE Comparator SHALL menandai TF tersebut
   sebagai `INSUFFICIENT_DATA` di Comparison_Report dan TIDAK menjalankan
   `run_backtest` untuk TF itu.
6. THE Comparator SHALL memakai nilai timestamp absolut (bukan jumlah bar)
   sebagai sumber kebenaran untuk alignment, sehingga TF dengan jumlah bar
   berbeda tetap mencakup periode kalender yang sama.

### Requirement 4: Trend Filter 4H Konsisten Antar TF

**User Story:** Sebagai trader, saya ingin filter trend 4H tetap memakai
data 4H asli untuk semua TF, sehingga karakter long-term filter tidak
berubah meski bar eksekusi lebih kecil.

#### Acceptance Criteria

1. THE Comparator SHALL meneruskan list candle Trend_Filter_4H yang sama
   (sumber: `eth_4h_4y.csv`) ke setiap pemanggilan `run_backtest` dalam
   satu Comparison_Run.
2. THE Comparator SHALL TIDAK melakukan resample candle 4H dari candle
   eksekusi (1m, 5m, 15m, atau 1h).
3. WHEN bar eksekusi memiliki `ts = T`, THE Backtest_Engine SHALL
   menerima slice 4H yang berisi semua candle 4H dengan `ts <= T` (No
   Lookahead Property; sudah diimplementasikan oleh `_slice_4h_upto`
   dan binary-search variant).
4. WHERE feature flag `btc_block_sell_overbought` di policy aktif, THE
   Comparator SHALL meneruskan `btc_candles_1h` dari
   `logs/data/btc_1h_4y.csv` dan mempertahankan No_Lookahead_Property
   yang sama (slice up to current bar).

### Requirement 5: Fairness Invariants

**User Story:** Sebagai reviewer, saya ingin satu Comparison_Run menjamin
bahwa setiap variabel non-TF identik antar TF, sehingga perbedaan metrik
benar-benar mencerminkan dampak TF.

#### Acceptance Criteria

1. THE Comparator SHALL memakai instance `SwingPolicyConfig` yang sama
   (object identity atau deep-equal) untuk semua TF dalam satu run.
2. THE Comparator SHALL memakai `initial_eth` dan `initial_usdc` yang
   sama untuk semua TF dalam satu run.
3. THE Comparator SHALL memakai instance `CostModel` yang sama untuk
   semua TF dalam satu run.
4. THE Comparator SHALL memakai `period_window` yang sama untuk semua
   TF dalam satu run.
5. THE Comparator SHALL memakai data Trend_Filter_4H yang sama untuk
   semua TF dalam satu run.
6. WHEN Comparison_Report ditulis, THE Comparator SHALL mencantumkan
   nilai dari setiap Fairness_Invariants pada bagian header report.
7. IF salah satu Fairness_Invariants berbeda antar TF di runtime (mis.
   policy_config di-mutate antara dua panggilan), THEN THE Comparator
   SHALL menggagalkan run dengan error eksplisit sebelum menulis report.
8. THE Comparator SHALL mengonversi `swing_*_cooldown_hours` dari
   `SwingPolicyConfig` ke jumlah bar yang setara per TF di dalam policy
   apabila policy memerlukan basis bar; bila policy memakai timestamp
   delta (jam aktual), tidak ada konversi yang perlu dilakukan.

   Catatan: cooldown dalam policy yang ada berbasis timestamp delta
   (jam aktual), sehingga 12 jam tetap = 12 jam baik di TF 1m maupun 1h.
   Requirement ini eksplisit agar future maintainer tidak salah ubah.

### Requirement 6: Warmup Bars Per TF

**User Story:** Sebagai engineer, saya ingin warmup_bars di-skala per TF
agar indikator (RSI 14, EMA 50/200) memiliki jendela kalender yang
serupa di setiap TF.

#### Acceptance Criteria

1. THE Comparator SHALL menghitung `warmup_bars` per TF dengan rumus
   yang setara dengan 220 jam kalender (≈ baseline 1H 220 bar).
2. WHEN TF = `1h`, THE Comparator SHALL memakai `warmup_bars = 220`.
3. WHEN TF = `15m`, THE Comparator SHALL memakai `warmup_bars = 880`
   (220 jam × 4 bar/jam).
4. WHEN TF = `5m`, THE Comparator SHALL memakai `warmup_bars = 2640`
   (220 jam × 12 bar/jam).
5. WHEN TF = `1m`, THE Comparator SHALL memakai `warmup_bars = 13200`
   (220 jam × 60 bar/jam).
6. THE Comparator SHALL mencatat nilai `warmup_bars` per TF di
   Comparison_Report.

### Requirement 7: Performance Optimization untuk TF Kecil

**User Story:** Sebagai user, saya ingin run pada TF 1m selesai dalam
waktu wajar di mesin lokal, sehingga eksperimen praktis dijalankan
berulang.

#### Acceptance Criteria

1. THE Comparator SHALL menyediakan implementasi `_slice_4h_upto` dan
   `_slice_btc_upto` berbasis binary search (kompleksitas O(log n) per
   panggilan) yang menggantikan implementasi linear default.
2. WHEN binary-search variant aktif, THE Comparator SHALL meng-cache
   array `ts` per identitas list (mis. `id(candles_4h)`) sehingga
   pembangunan ulang tidak terjadi setiap bar.
3. THE Comparator SHALL membersihkan cache binary-search di antara
   pemanggilan TF berbeda untuk mencegah hasil ter-cache mempengaruhi
   run berikut.
4. THE Comparator SHALL menyelesaikan satu run lengkap (4 TF: 1h, 15m,
   5m, 1m) pada data 1 tahun dalam waktu < 600 detik wall-clock pada
   mesin pengembangan default user (referensi: hasil dari
   `_exp_low_tf_v2.py` yang sudah ada).
5. THE Comparator SHALL melaporkan elapsed time per TF (dalam detik) di
   Comparison_Report.

### Requirement 8: Comparison Report Output

**User Story:** Sebagai user, saya ingin output berbentuk tabel metrik
yang bisa langsung dibaca dan disimpan ke file, sehingga saya bisa
share hasil dan bandingkan run berbeda.

#### Acceptance Criteria

1. THE Comparator SHALL menulis Comparison_Report ke file dengan path
   `logs/mtf_comparison_<YYYYMMDD_HHMMSS>.txt` di akhir run.
2. THE Comparison_Report SHALL berisi, untuk setiap TF:
   `tf`, `bars_loaded`, `bars_analyzed`, `elapsed_seconds`,
   `initial_eth`, `initial_usdc`, `final_eth`, `final_usdc`,
   `final_value_usd`, `eth_growth_pct`, `eth_accumulated`,
   `buy_and_hold_eth`, `eth_growth_vs_hodl_pct`, `trades`,
   `round_trips`, `wins`, `losses`, `win_rate`,
   `profit_factor` (USD), `eth_profit_factor`, `expectancy_eth`,
   `max_drawdown_pct`, `sharpe_proxy`, `total_fees_usd`, `verdict`.
3. THE Comparator SHALL juga menulis representasi machine-readable dari
   data tabel ke `logs/mtf_comparison_<YYYYMMDD_HHMMSS>.csv` dengan
   header dan satu baris per TF.
4. THE Comparator SHALL menulis Run_Manifest ke
   `logs/mtf_comparison_<YYYYMMDD_HHMMSS>.manifest.json` berisi:
   policy_config snapshot, cost_model snapshot, period_window,
   initial_eth, initial_usdc, daftar TF, daftar path file data
   beserta size & row count, dan timestamp run.
5. THE Comparator SHALL juga mencetak tabel ringkas ke stdout dalam
   format yang sama dengan `_exp_low_tf_v2.py` (kolom: TF, Bars,
   Time(s), Final ETH, Growth%, Trades, MaxDD%, Fees$).
6. WHEN suatu TF gagal (lihat Requirement 1.6 atau 3.5), THE
   Comparison_Report SHALL menampilkan baris untuk TF tersebut dengan
   penanda status (`ERROR` atau `INSUFFICIENT_DATA`) dan pesan
   penyebab, sementara TF lain tetap dilaporkan normal.

### Requirement 9: Insight & Verdict Per TF

**User Story:** Sebagai trader, saya ingin laporan ringkas yang
menjawab "apakah strategi ini transferable ke TF X" dengan verdict
yang jelas, sehingga saya tidak perlu menafsirkan tabel metrik mentah.

#### Acceptance Criteria

1. THE Comparator SHALL menggunakan `SwingBacktestResult._verdict()`
   yang sudah ada sebagai dasar verdict per TF.
2. THE Comparator SHALL menambahkan tag perbandingan relatif vs
   baseline 1H untuk setiap TF non-1H, dengan kategori:
   `BETTER_THAN_1H` (eth_growth_pct TF > eth_growth_pct 1H),
   `WORSE_THAN_1H` (sebaliknya), atau `TIE` (selisih < 0.5%).
3. THE Comparator SHALL menulis blok "INSIGHTS" di Comparison_Report
   dengan minimal:
   (a) TF dengan ETH growth tertinggi,
   (b) TF dengan max drawdown terkecil,
   (c) TF dengan total fees terbesar (indikator over-trading),
   (d) catatan tekstual bila ada TF yang punya `round_trips < 5`
       (sample size kecil).
4. THE Comparator SHALL TIDAK memberi rekomendasi "live" / "production"
   atau "deploy" — verdict bersifat deskriptif, bukan prescriptive.

### Requirement 10: CLI Runner

**User Story:** Sebagai user di Windows, saya ingin menjalankan
perbandingan dengan satu perintah dari prompt, sehingga saya tidak
perlu mengingat path Python atau argument panjang.

#### Acceptance Criteria

1. THE Comparator SHALL menyediakan entry point Python yang dapat
   dieksekusi via `python -m <module>` atau `python <script_path>`.
2. THE Comparator SHALL mendukung argumen CLI:
   `--tfs` (daftar TF dipisahkan koma, default `1h,15m,5m,1m`),
   `--initial-eth` (float, default 0.5),
   `--initial-usdc` (float, default 2000.0),
   `--period-days` (int, default 365),
   `--out-prefix` (string, default `mtf_comparison`).
3. WHEN argumen CLI tidak valid (mis. TF tak dikenal, angka negatif),
   THE Comparator SHALL keluar dengan exit code 2 dan pesan error
   eksplisit pada stderr; SHALL TIDAK memuat data atau menulis
   report apa pun.
4. THE Comparator SHALL menyediakan wrapper batch script
   `mtf_compare.bat` di root proyek yang memanggil entry point Python
   dengan virtualenv `.venv` proyek.
5. WHEN semua TF berhasil dieksekusi, THE Comparator SHALL keluar
   dengan exit code 0.
6. WHEN ada satu atau lebih TF gagal namun setidaknya satu TF berhasil,
   THE Comparator SHALL keluar dengan exit code 0 dan menulis report
   parsial.
7. WHEN daftar TF resolved kosong (mis. `--tfs ""` setelah trimming),
   THE Comparator SHALL keluar dengan exit code 0 tanpa menulis report.
8. IF semua TF yang diminta gagal dalam satu run (jumlah TF diminta
   > 0 dan jumlah TF berhasil = 0), THEN THE Comparator SHALL keluar
   dengan exit code 2.

### Requirement 11: No-Lookahead Correctness Property

**User Story:** Sebagai reviewer, saya ingin jaminan bahwa policy
tidak pernah melihat data masa depan, sehingga hasil backtest valid
dan tidak overstate edge.

#### Acceptance Criteria

1. WHEN `evaluate(...)` dipanggil dengan slice candle eksekusi yang
   berakhir pada `ts = T`, THE Backtest_Engine SHALL menjamin slice
   tersebut hanya berisi candle dengan `ts <= T`.
2. WHEN `evaluate(...)` dipanggil pada bar dengan `ts = T`, THE
   Backtest_Engine SHALL meneruskan slice 4H yang hanya berisi candle
   dengan `ts <= T` (sudah diimplementasikan oleh `_slice_4h_upto`).
3. WHERE BTC cross-pair signal aktif, THE Backtest_Engine SHALL
   meneruskan slice BTC yang hanya berisi candle dengan `ts <= T`
   (sudah diimplementasikan oleh `_slice_btc_upto`).
4. THE Comparator SHALL memvalidasi properti ini melalui property-based
   test yang membangkitkan input candle 4H acak dan memverifikasi
   bahwa hasil dari binary-search variant identik dengan implementasi
   linear referensi pada setiap `ts` query.

### Requirement 12: Determinism Correctness Property

**User Story:** Sebagai user, saya ingin run yang sama menghasilkan
angka yang sama persis, sehingga eksperimen reproducible dan diff
antar run mengindikasikan perubahan nyata.

#### Acceptance Criteria

1. WHEN Comparator dijalankan dua kali dengan input identik (data
   file, policy config, cost model, modal awal, period_window, TF
   list), THE Comparator SHALL menghasilkan nilai numerik
   `final_eth`, `final_usdc`, `eth_growth_pct`, `trades`,
   `round_trips`, `wins`, `losses`, `total_fees_usd`,
   `max_drawdown_pct` yang identik antar dua run untuk setiap TF.
2. THE Comparator SHALL TIDAK memakai sumber non-determinisme (mis.
   `random` tanpa seed, `set` iteration order yang dipakai untuk
   urutan trade, waktu wall-clock sebagai input policy).
3. WHERE penggunaan `random` diperlukan oleh modul lain, THE
   Comparator SHALL meng-set seed eksplisit sebelum memanggil
   `run_backtest`.
4. THE Comparator SHALL memvalidasi properti ini melalui property-based
   test yang menjalankan `run_backtest` dua kali pada slice candle
   yang sama dan membandingkan field numerik dari `SwingBacktestResult`.

### Requirement 13: Fairness Invariants Correctness Property

**User Story:** Sebagai reviewer, saya ingin jaminan terprogram
bahwa Fairness_Invariants tidak terlanggar di runtime, sehingga
report tidak pernah menyesatkan pembaca.

#### Acceptance Criteria

1. THE Comparator SHALL menyimpan snapshot `(policy_config, cost_model,
   initial_eth, initial_usdc, period_window, trend_filter_4h_ts_range)`
   sebelum eksekusi TF pertama.
2. WHEN TF berikutnya akan dijalankan, THE Comparator SHALL
   memverifikasi snapshot yang sama masih berlaku (deep-equal pada
   policy_config dan cost_model, identitas pada list 4H bila tidak
   re-load).
3. IF verifikasi snapshot gagal pada salah satu TF, THEN THE
   Comparator SHALL menggagalkan run dengan exception yang menyebut
   field mana yang berubah.
4. THE Comparator SHALL memvalidasi properti ini melalui property-based
   test yang men-generate berbagai `SwingPolicyConfig` acak dan
   memastikan: untuk dua TF yang sama dijalankan berurutan dengan
   config identik, snapshot Fairness_Invariants tetap match.

### Requirement 14: Period Window Invariance Correctness Property

**User Story:** Sebagai analyst, saya ingin jaminan bahwa filter
periode kalender bekerja konsisten di semua TF, sehingga TF berbeda
benar-benar mencakup rentang waktu yang sama.

#### Acceptance Criteria

1. WHEN `period_window = (start_ts, end_ts)` aktif untuk satu run,
   THE Comparator SHALL memastikan setiap list candle eksekusi yang
   diteruskan ke `run_backtest` memenuhi:
   `min(c.ts for c in slice) >= start_ts` dan
   `max(c.ts for c in slice) <= end_ts`.
2. WHEN `period_window` aktif, THE Comparator SHALL memastikan
   timestamp pertama dan terakhir dari slice eksekusi pada setiap TF
   berada dalam toleransi satu interval TF dari `start_ts` dan
   `end_ts` masing-masing (mis. untuk TF 5m toleransi 300 detik).
3. THE Comparator SHALL memvalidasi properti ini melalui property-based
   test yang men-generate `period_window` acak (subset valid dari
   data) dan TF acak, lalu memverifikasi invariant timestamp di atas.
