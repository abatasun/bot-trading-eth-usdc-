# Bot Development Roadmap — Next Steps

> **Last updated**: 2026-05-18
> **Current phase**: Live observation (Phase 1)
> **Next milestone**: 2026-06-17 (30 hari evaluasi pertama)

---

## 📊 Current State Summary

### Production Setup (validated walk-forward 4y)

| Layer | Setting |
|---|---|
| Setting | MODERATE (RSI 68/35, tranche 25%/30%) |
| Bull-block-sell | ON @5% (4H ETH) |
| BTC overbought block | ON @70 (4H BTC) |
| ema_gate filter | DISABLED |
| Bearish buy mult | 1.0 (no throttle) |
| MTF block sell | OFF |

### Backtest Performance (8-fold walk-forward, 4 tahun ETH)

- Mean ETH growth per fold: **+155.1%**
- Min fold: **+98.4%**
- 8/8 fold positif
- Stdev: 47.6 (lower than baseline)

### Bots Running

1. ✅ DCA Bot (paper, $3,146 modal)
2. ✅ Swing Bot (paper, 0.5 ETH + $2,000)
3. ✅ Snapshot Logger (5-menit interval)
4. ✅ Alert Daemon (60s, Telegram)
5. ✅ Monitor Daemon (hourly + daily summary + anomaly alerts)

---

## ⏰ Phase Timeline

### Phase 1 — Live Observation (sekarang → 2026-06-17)

**Tujuan**: validate apakah backtest reflective dari live performance

**Tidak boleh dilakukan**:
- ❌ Ubah policy code
- ❌ Ubah .env settings
- ❌ Audit filter lain
- ❌ Tambah signal baru

**Yang harus dilakukan**:
- ✅ Cek dashboard `monitor.bat` periodically
- ✅ Observe Telegram alerts
- ✅ Catat anomaly atau perilaku tidak sesuai backtest
- ✅ Biarkan bot bekerja

### Phase 2 — Evaluate (mulai 2026-06-17)

**Tujuan**: review live data, decide next direction

**Kriteria evaluasi**:
1. **Live performance vs backtest expectation**
   - Backtest expectation: ~+155%/fold = ~+19% per bulan rata-rata
   - Live target: at least +5-15% per bulan (realistis 30-70% dari backtest)
2. **Quality metrics**
   - Apakah filter bekerja seperti expected? (cek `SELL blocks` di monitor)
   - Berapa kali BUY trigger? Match rate dengan backtest?
   - Slippage real vs estimasi?
3. **Health metrics**
   - Uptime bot (target >99%)
   - Error count
   - API failure rate

**Decision tree**:
- ✅ Live aligned dengan backtest → confidence tinggi, lanjut ke Phase 3
- ⚠️ Live diverge significantly → investigate gap, tunda Phase 3
- ❌ Live disastrous → pause bot, debug

### Phase 3 — Improvement (setelah Phase 2 PASS)

**Pilih 1-2 items dari Tier 1 (low effort, high value)**:

#### Take Profit Logic (3-5 hari)
Bot sekarang tidak punya logic "jual saat profit X%". Tambah:
- Trailing stop di position-level
- Take profit ladder (jual 30% di +20%, 30% di +50%, dll)
- Volatility-based TP

**Expected**: smoother equity curve, locked-in profits

#### Position Sizing Dinamis (2-3 hari)
- Max ETH allocation cap (mis. 80% portfolio)
- Volatility-adjusted sizing (size kecil saat ATR tinggi)
- Kelly criterion sizing

**Expected**: +5-15% return per unit risk

### Phase 4 — Scaling (setelah Phase 3 PASS)

**Infrastructure hardening**:
- VPS deployment (uptime 99.9%)
- Web dashboard remote
- Multi-wallet management

**Strategy diversification**:
- Pair trading (long ETH short BTC saat ratio extreme)
- Multi-asset (SOL, LINK accumulator)
- Idle USDC yield farming

---

## 🚨 Trigger Conditions (Re-engage Lebih Cepat)

Aku ingatkan: kembali kerjakan bot **lebih cepat** kalau salah satu kondisi ini terjadi:

### Trigger 1: Significant divergence (Phase 1 abort)
- Live performance < -10% dari ekspektasi backtest dalam 7 hari
- Multiple errors di events.csv (>20 di 24h)
- Bot tidak trading sama sekali padahal kondisi favorable
- Emergency stop triggered

### Trigger 2: Market regime change
- ETH moves >30% dalam 1 minggu (extreme volatility)
- BTC dominance major shift (>5%)
- DeFi/crypto narrative shift signifikan

### Trigger 3: User psychological signal
- Kamu merasa tidak nyaman dengan posisi
- Kamu mau scale up modal (perlu validation lebih)
- Kamu lihat bot mengeluarkan tidak masuk akal

---

## 📝 Audit History (sudah dilakukan)

| Filter | Action | Δ Mean |
|---|---|---|
| `ema_gate_ok` (1H trend) | DISABLED | +26.4pp ⭐ |
| `bearish_buy_size_mult` | 0.4 → 1.0 | +9.7pp ⭐ |
| `bull_block_sell` | added @5% | +13.2pp |
| `btc_block_sell_overbought` | added @70 (4H) | +13.3pp |
| `block_atr_spike` SELL | tested | inactive (no change) |
| `mtf_block_sell_1d_parabolic` | tested | overlap (no change) |
| `shallow_buy` params | audited | marginal (<1pp) |
| `sell_*` filters | audited | optimal as-is |

---

## 🎯 Pertanyaan untuk Phase 2 Review

Saat 30 hari sudah berlalu, jawab pertanyaan ini:

1. Berapa total ETH terkumpul (DCA + Swing)?
2. Equity USD vs initial — naik berapa %?
3. Berapa kali Swing bot trade? (Target: 2-5x per bulan)
4. Berapa kali filter (bull/btc) men-block SELL? Apakah berguna?
5. Apakah ada pattern aneh (mis. always missing bottoms)?
6. ETH price selama periode — naik atau turun?
7. Vs Buy & Hold simple — outperform atau underperform?

Jawaban ini akan menentukan arah Phase 3.

---

## 📬 Reminder Setup

Monitor daemon akan kirim Telegram reminder pada:
- **Hari 7** (2026-05-25): cek health awal
- **Hari 14** (2026-06-01): mid-point review
- **Hari 30** (2026-06-17): full evaluation, baca file ini lagi
- **Hari 60** (2026-07-17): kalau Phase 3 belum dimulai

Reminder text akan include link ke file ini.

---

## 💡 Catatan Tambahan

- Bot ini **paper mode** sekarang. Kalau live mode dipakai, semua perhitungan tetap valid tapi ada real money on the line — extra caution.
- Backtest pakai data ETHUSDC + BTCUSDT 4 tahun. Performance future bisa berbeda jika market regime shift drastis.
- Log files di `logs/` adalah **source of truth**. Selalu cek sebelum ambil decision.
