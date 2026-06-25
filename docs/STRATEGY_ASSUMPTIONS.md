# Swing Accumulator — Asumsi, Reasoning, Failure Modes

Dokumen ini sebagai journal pribadi: kenapa strategi swing dirancang seperti
sekarang, asumsi apa yang dia bawa, kapan dia gagal, dan bagaimana mengukur
sukses. Update saat parameter berubah atau saat ada insight baru dari paper run /
backtest.

---

## 1. Tujuan Strategi

**Tujuan utama**: mengakumulasi **lebih banyak ETH** dengan modal awal mix
(ETH + USDC), bukan return USD.

**Metrik yang dipakai**:
- ETH growth % (jumlah ETH akhir vs awal) — *primary*
- Profit factor ETH per round-trip
- vs Buy & HODL ETH (selisih) — strategi harus minimal mendekati HODL ETH

**Yang BUKAN tujuan**:
- USD-denominated return (boleh saja USD turun jika ETH bertambah)
- High-frequency profit
- Always-in-market

---

## 2. Filosofi Inti

> "Beli kapitulasi, jual euforia. Kalau pasar netral, diam saja."

Strategi adalah **contrarian + patient**. Bot lebih sering di posisi *no_trigger*
daripada eksekusi. Itu desain, bukan bug.

Tidak masuk berarti tidak rugi (peluang hilang ≠ kerugian). Salah masuk = rugi
real. Strategi memilih opportunity cost daripada drawdown.

---

## 3. Komponen Sinyal

### Trend filter (4H)
- EMA100 vs EMA200 di timeframe 4H untuk menentukan regime BULL/BEAR/NEUTRAL.
- *Asumsi*: trend 4H lebih stabil daripada 1H, mengurangi whipsaw.
- *Reasoning*: kalau pasar bear berat, kurangi atau blokir BUY supaya tidak
  kena falling knife. Kalau bull, full size.

### BUY DEEP — kapitulasi
Semua syarat harus terpenuhi:

| Filter | Threshold | Reasoning |
|---|---|---|
| RSI(14, 1H) | ≤ 30 | oversold klasik |
| Dist EMA50 (1H) | ≤ -3% | harga sudah jauh di bawah rata-rata |
| ATR spike | 1.5×–3.5× | volatilitas naik (panic) tapi belum flash crash |
| Volume recovery | ≥ 1.2× rata-rata | smart money mulai masuk |
| Bullish rejection | True | hammer candle = penjualan ditolak |
| Anti-FOMO | < +8% di atas EMA | jangan beli saat sudah pump |

**Kunci**: kombinasi ini jarang muncul. Hit rate berdasar diagnose: 0–0.5% bar.

### SELL — distribusi
Semua syarat:

| Filter | Threshold | Reasoning |
|---|---|---|
| RSI ≥ 75 | overbought |
| Dist EMA ≥ +6% | jauh di atas rata-rata |
| Vol spike ≥ 1.5× | distribution / FOMO buying |
| ATR < 2.5× | bukan flash spike (tunggu konfirmasi) |

### SHALLOW BUY — re-entry ringan
Hanya aktif **setelah pernah SELL**. Tujuannya: kalau jual di puncak, lalu
harga drop sedikit, masuk lagi tanpa nunggu kapitulasi.

| Filter | Threshold |
|---|---|
| RSI ≤ 42 | mild oversold |
| Dist EMA ≤ -1% | sedikit di bawah |
| Vol ≥ 0.8× | tidak ekstrem rendah |
| Min USDC tersisa | ≥ 30% | jangan all-in di shallow |

### Risk
- Max trades / hari: 4 (anti-overtrading)
- Emergency stop: drawdown ≥ 25% dari equity peak → bot stop sampai reset manual
- Min trade: $50 atau 0.005 ETH (ekonomis vs gas)
- Cooldown 12–18 jam antar trade jenis sama

---

## 4. Asumsi Yang Bisa Salah

### Tentang data
- **Data OHLCV agregat** (CoinGecko + GeckoTerminal pool volume) — bukan native
  pool 1H. Konsekuensi: candle "hammer" mungkin tidak terdeteksi karena agregat
  rata-rata. Diagnose menunjukkan `is_bullish_rejection = 0/1947 bar` dalam
  90 hari → filter ini de-facto **selalu blok BUY DEEP**.
- *Action*: pertimbangkan `--buy-skip-rejection` untuk backtest atau mode live
  yang pakai pool data native.

### Tentang biaya
- Paper cost model under-counts ~0.3% per swap vs real Uniswap V3 (validated
  via `_validate_paper_vs_real.py`). Backtest result terlalu konservatif.
- Real result bisa **lebih baik** dari simulasi di sisi cost.
- Tapi tidak memodelkan: MEV sandwich serius (bukan public RPC), gas spike di
  jam peak, kegagalan tx (revert).

### Tentang regime
- EMA filter 4H asumsi pasar punya tren multi-day yang konsisten.
- *Failure mode*: choppy market dengan flip bull/bear setiap 1–2 hari →
  filter terus salah arah, blokir BUY saat seharusnya beli, izinkan saat
  seharusnya tidak.

### Tentang likuiditas
- Asumsi pool 0.05% di Base selalu likuid untuk size kita ($50-$1000).
- *Failure mode*: malam hari Asia (volume rendah) atau saat market crash extreme
  → slippage real bisa >> 0.5% slippage_bps yang di-set.

---

## 5. Failure Modes

| Skenario | Apa yang terjadi | Bagaimana strategi react |
|---|---|---|
| Sustained downtrend (60+ hari, no rebound) | BUY trigger keep firing tapi harga terus turun | Drawdown akumulasi, akhirnya hit emergency stop 25% |
| Sustained sideways (range 5%) | Tidak ada trigger sama sekali | Idle, miss DCA opportunity |
| V-shaped recovery (drop tajam 1 hari, langsung pulih) | Mungkin BUY trigger di bottom + SELL setelah recovery | Ideal case |
| Crash flash + slow recovery | BUY trigger mungkin terlalu cepat (ATR > 3.5× = blocked) | Miss bottom |
| Long bull run | RSI rare touch 75 (tetap overbought lama) | Miss SELL, equity peak naik tapi tidak realisasi profit |
| Pump-and-dump cycle cepat | SELL → SHALLOW BUY mungkin masuk perangkap | Lose ETH gradually |

---

## 6. Definisi Sukses (Sebelum Live)

Sebelum modal real, paper run harus mencapai:

- [ ] Min **20 round-trip** trade (sample size cukup)
- [ ] ETH growth ≥ +5% di periode paper
- [ ] Max drawdown ≤ 15%
- [ ] Profit factor ETH ≥ 1.5
- [ ] Tidak hit emergency stop
- [ ] Out-perform Buy & HODL ETH minimal break-even

Saat ini (Mei 2026): paper 0 round-trip dalam 1 hari. Belum cukup data.

---

## 7. Catatan Hasil Eksperimen

### 2026-05-15 (start paper)
- Modal 0.5 ETH + $2000 USDC, equity $3146
- Tick interval 1H

### 2026-05-16 (24 jam pertama)
- 0 trade. Market sideways → bearish ringan ($2225 → $2175)
- RSI sempat 18.9 (extreme oversold!) tapi dist EMA tidak tembus -3%
- Bullish rejection candle TIDAK pernah muncul → BUY DEEP gagal

### Backtest 90 hari (data 2167 bar 1H)
- ETH growth +114.8% (excellent!)
- Tapi vs HODL ETH **-31.7%** (HODL menang)
- Sample 2 round-trip terlalu kecil
- BUY DEEP fire 0 kali di 90 hari (bottleneck: bullish_rejection 0/1947)
- Trade aktual semua dari SELL (3 fire) + SHALLOW BUY (391 hit, dibatasi cooldown)

### Optimize (grid-search 144 kombinasi)
- **SEMUA top 15 kombinasi: hasil identik** (+114.80% growth, PF 3.58, MaxDD 8.71%)
- Kesimpulan: parameter sell_rsi/buy_rsi/tranche tidak berpengaruh karena BUY DEEP
  tidak pernah trigger. Yang menentukan trade aktual adalah SHALLOW BUY (di luar grid).
- Grid optimize default tidak mencakup parameter shallow → optimize tidak informatif untuk dataset ini.

### Test --buy-skip-rejection
- Hasil **identik** dengan baseline (+114.80%)
- Bullish_rejection bukan satu-satunya bottleneck. Kombinasi RSI≤30 + dist≤-3% + ATR 1.5-3.5x
  tidak pernah co-occur di data 90 hari ini.

### Walk-forward (4 fold @ ~541 bar/fold)
| Fold | B&H% | Growth% | Round-trips |
|---|---|---|---|
| 1 | +1.6% | 0.00% (no trade) | 0 |
| 2 | +5.3% | 0.00% (no trade) | 0 |
| 3 | +8.7% | +105.79% | 1 |
| 4 | -6.6% | 0.00% (no trade) | 0 |

- **3 dari 4 fold ZERO trade**. Strategi sangat sparse.
- Stdev growth 45.81 vs mean 26.45 → tidak stabil
- Total 1 round-trip di 4 fold = sample size kritis
- **Edge belum bisa dibuktikan** dengan data sample ini

### Insight kunci
- Strategi sebagaimana di-set **terlalu konservatif untuk timeframe 1H + data agregat**
- Bottleneck utama: kombinasi 6 kondisi BUY DEEP × data agregat hampir mustahil match
- Trade real datang dari **SHALLOW BUY tier** dan **SELL tier** saja
- Modal awal yang lebih bias ke ETH (mis. 0 ETH + $5000) bisa beda hasil — modal hybrid sekarang menyebabkan growth dihitung dari ETH minimal

### Loosened BUY DEEP eksperimen (variant A)
Override CLI: `--buy-dist-ema -2.0 --buy-atr-min 1.0 --buy-atr-max 4.0 --buy-vol-recovery 1.0 --buy-skip-rejection`

**Single backtest 90 hari:**
- ETH growth **+170.66%** (vs baseline +114.80%)
- 12 eksekusi (vs 10), MaxDD 12.24% (vs 8.71%)
- vs HODL ETH gap mengecil ke -14.12% (dari -31.85%)

**Walk-forward 4 fold:**
| Fold | B&H% | Growth% (loosen A) | Growth% (baseline) | Trips |
|---|---|---|---|---|
| 1 | +1.6% | **+120.60%** | 0.00% | 0 |
| 2 | +5.3% | **+109.65%** | 0.00% | 0 |
| 3 | +8.7% | +105.09% | +105.79% | 1 |
| 4 | -6.6% | 0.00% (no trade) | 0.00% | 0 |

- Mean growth **+83.83%** (vs baseline +26.45%)
- 3/4 fold positif (vs 1/4)
- Fold BEAR (-6.6%) tetap no-trade → strategi tidak rugi di bear

**Catatan:** profit factor ETH = 0 (round-trip semua loss), tapi total ETH ter-akumulasi naik karena frekuensi entry lebih tinggi pada dip.

---

### Backtest 1 TAHUN (Binance ETHUSDC, 8540 bar 1H)

Setelah dapat akses data 1 tahun via Binance (`_fetch_binance_history.py`),
hasil sangat berbeda dari sample 90 hari:

| Metrik | Sample 90 hari | **Sample 1 tahun** |
|---|---|---|
| Bars | 1947 | **8540** |
| Eksekusi | 10 | **29** |
| Round-trips | 2 | **7** |
| Round-trip wins | 1W 1L | **0W 7L** |
| ETH growth | +114.80% | +114.39% |
| Vs HODL ETH | -31.7% | -16.04% |
| **Max drawdown** | 8.71% | **60.58%** ⚠️ |
| Verdict | "PROMISING" | **"KALAH HODL"** |

**MaxDD 60% > emergency_dd_pct 25%** → dalam kondisi 1 tahun, strategi sudah pasti hit emergency stop berkali-kali. Sample 90 hari tenang adalah artefak.

### Walk-forward 12 fold @ ~30 hari (1 tahun, 12 regime berbeda)

Mean growth +42.15%, **8/12 fold positif (66%)**, Stdev 40.53.

**Pattern regime yang muncul:**
- 🟢 **Strategi MENANG di**: sideways + bear ringan + bear kuat (pasif, no trade)
- 🔴 **Strategi KALAH di**: bull kuat (fold 2: B&H +29%, strategi -4.9%; fold 3: B&H +31%, strategi +40% — underperform)
- 🔴 **Outlier worst (fold 11)**: flat market $1972-$2393, strategi -30% growth — kemungkinan beli di puncak lalu drop tajam

**Kesimpulan strategis:**
Strategi swing-accumulator ini **bukan all-weather**. Dia work di market oscillate moderate, gagal di trend kuat (bull or bear extreme). Contrarian-mean-reversion memang punya pattern ini — masuk akal.

---

### Backtest 1 TAHUN — DCA Accumulator (komparasi)

Setelah swing diuji, saya jalankan backtest **DCA Accumulator** (existing
`accumulator_paper`) di data 1 tahun yang sama untuk apple-to-apple comparison.
Modal $3,146 USDC pure (sama dengan swing equity awal).

| Metrik | Swing | **DCA Accumulator** | HODL ETH |
|---|---|---|---|
| ETH terkumpul | 1.072 ETH | **1.247 ETH** | 1.257 ETH |
| Final value USD | $2,461 | **$2,864** | $2,742 |
| Eksekusi | 29 | 8 | 0 |
| Total fees | $58 | $12 | $0 |
| Max DD | 60.58% | n/a (DCA tidak realize loss) | ~40% (Apr crash) |
| Avg cost vs market | n/a | **-22.3% (beli lebih murah)** | n/a |
| vs HODL ETH (final value) | -10.2% | **-3.1%** | baseline |

**DCA mengalahkan swing dengan margin signifikan**:
- 16% lebih banyak ETH (+0.175 ETH)
- $403 lebih banyak USD value
- 3.6× lebih sedikit eksekusi
- 5× lebih sedikit fee
- DCA -3.1% dari HODL (vs swing -10.2%) → DCA hampir tied dengan HODL

**Konsekuensi strategis**: DCA accumulator dengan rules sederhana
(weekly $200 + dip 6% +$300 + drawdown 12% +$500) **adalah baseline
yang lebih baik** untuk akumulasi ETH di periode ini.

---

## A/B Test (mulai 2026-05-17)

Karena 1 backtest tidak cukup untuk pivot keputusan, dijalankan paralel:

| Bot | Modal awal | Strategi |
|---|---|---|
| Swing (terminal 3) | 0.5 ETH + $2,000 = $3,146 | Contrarian RSI/EMA/ATR |
| DCA (terminal 9) | $3,146 USDC pure | Weekly $200 + dip + DD |

Daily summary script (`_daily_summary.py`) sudah di-update untuk track keduanya
dan ngitung head-to-head delta. Schedule task EthBot_DailySummary (08:00 daily)
otomatis kirim ke Telegram.

Periode evaluasi target: **30-60 hari** sebelum decision strategis.

---

## 8. Rekomendasi Aksi Konkret (UPDATED dengan data 1 tahun)

Berdasar data sample yang ada (Mei 2026):

### Prioritas tinggi
1. **Loosen BUY DEEP filters atau nonaktifkan**: dist EMA dari -3% ke -2%, ATR range 1.2–4.0×.
   Tujuan: BUY DEEP harus kadang trigger, kalau tidak strategi de-facto SHALLOW-only.
2. **Tambah parameter SHALLOW ke optimize grid**: shallow_rsi_max, shallow_dist_ema_pct,
   shallow_tranche_pct, cooldown. Ini parameter yang benar-benar nge-drive trade.
3. **Validasi data native pool** (DexScreener atau pool langsung) bukan agregat
   CoinGecko — lihat apakah candle wick lebih informatif untuk filter rejection.

### Prioritas medium
4. Coba modal awal full-USDC (mis. 0 ETH + $5000) untuk lihat strategi yang
   "akumulasi murni dari nol"
5. Backtest dengan dataset lebih panjang (cari API yang ngasih 6+ bulan native pool)

### Prioritas rendah
6. Tweak `bearish_block_buy=True` saat regime BEAR — kurangi false BUY
7. Pertimbangkan timeframe trade alternatif (15m atau 4H direct)

---

## 9. TODO Future Tweaks

- [ ] Implementasi prio #1 (loosen BUY DEEP) → backtest ulang
- [ ] Custom optimize script yang sweep param SHALLOW
- [ ] Ganti OHLCV provider ke native pool data
- [ ] Long backtest (180+ hari) saat data tersedia
- [ ] Live testing kecil ($50–$100) setelah paper run minimal 2 minggu

---

## 10. Glossary

- **ETH growth**: (ETH_akhir / ETH_awal − 1) × 100%
- **Round-trip**: pasangan buy + sell yang match (FIFO/LIFO matching)
- **Profit factor (ETH)**: total ETH gain / total ETH loss across round-trips
- **Tranches**: pembagian ukuran posisi (1 trigger = 1 tranche, max N tranches per arah)
- **Equity peak**: nilai USD tertinggi sepanjang hidup state
- **Bars dianalisis**: total candle 1H setelah warmup (220 bar untuk EMA200 4H)

---

*Update terakhir: 2026-05-16*
