# Bot Recovery Procedures

> **Last updated**: 2026-05-18
> **Audience**: kamu (operator) saat ada anomaly atau emergency

Dokumen ini panduan **apa yang harus dilakukan** kalau bot bermasalah, terutama saat live mode. Read once, bookmark, kalau panic baca lagi.

---

## 🚨 Emergency Stop (Most Important)

### Kapan pakai
- Bot trade ke arah salah berkali-kali (>3 trade rugi berturut)
- Detect anomaly serius (slippage tinggi >2%, frequent revert)
- Wallet balance turun lebih cepat dari expectation
- Suspect wallet di-compromise
- Mau adjust setting/code dengan aman

### Cara
```
double-click emergency_stop.bat
```

Atau dari terminal:
```bat
.\emergency_stop.bat
```

**Yang terjadi**:
1. Semua python.exe (bot, monitor, alert) di-kill
2. Semua cmd window bot di-close
3. State files **TIDAK** dihapus — posisi aman, restart aman

---

## 📋 Diagnostic Procedures

### Cek Status Bot
```bat
monitor.bat
```
Lihat: process count, last update time, anomalies.

### Cek State File (Paper)
```bat
type logs\swing_state.json
type logs\accumulator_state.json
```
Pastikan: `updated_at` recent (< 1 jam), `paper_portfolio` sesuai expectation.

### Cek Wallet (Live)
```bat
.venv\Scripts\python.exe -m scripts.wallet_health
```
Verify: wallet address benar, ETH balance ≥ min_eth_for_gas, USDC balance match expected.

### Cek Live Transaction History
```bat
type logs\live_tx_audit.csv
```
Atau di Excel: detail setiap live swap (gas, slippage, tx hash).

### Cek Recent Errors
```bat
.venv\Scripts\python.exe -m scripts.monitor --tail 24h
```
Section "HEALTH" akan menampilkan error count last 24h.

---

## 🔥 Recovery Scenarios

### Scenario 1: Bot Crash / Window Tertutup

**Symptom**: cmd window bot menutup sendiri, atau process count rendah di dashboard.

**Action**:
1. Run `monitor.bat` untuk verify mana yang stopped
2. Cek error log: `type logs\events.csv` (last 50 lines)
3. Restart bot: `run_all_bots.bat` (akan spawn 5 window)
4. Re-verify dengan `monitor.bat`

**State**: aman karena state files persist. Bot resume dari posisi sebelumnya.

---

### Scenario 2: Live Transaction Stuck/Failed

**Symptom**: Telegram alert "tx reverted" atau bot log error berulang.

**Action**:
1. **STOP bot** segera: `emergency_stop.bat`
2. Cek tx hash di basescan: `https://basescan.org/tx/<hash>`
3. Identifikasi penyebab:
   - **Insufficient gas**: topup ETH ke wallet
   - **Slippage exceeded**: market terlalu volatile, naikkan `slippage_bps`
   - **Approval failed**: re-approve manually
   - **Pool issue**: cek apakah Uniswap V3 ETH/USDC pool aktif
4. Resolve issue
5. Re-verify dengan `monitor.bat`
6. Restart bot

---

### Scenario 3: Wallet Balance Mismatch (Live Mode)

**Symptom**: `wallet_health.py` show balance ≠ state file expectation.

**Action**:
1. **STOP bot** segera (jangan biarkan trade lanjut dengan asumsi salah)
2. Investigasi penyebab:
   - Manual transfer? Cek basescan transaction history
   - Unauthorized swap? **Suspect wallet compromise**
   - Bot bug? Cek live_tx_audit.csv vs basescan
3. Kalau **wallet compromise dicurigai**:
   - **JANGAN restart bot dengan wallet ini**
   - Transfer remaining balance ke wallet baru
   - Generate private key baru, update .env
   - Audit semua approvals: `https://revoke.cash`
4. Update state file manual untuk match real balance
5. Restart bot

---

### Scenario 4: Emergency Stop Triggered (Equity DD > 25%)

**Symptom**: Telegram alert `⚠ EMERGENCY STOP: equity drawdown 25%+`.

**Action**:
1. Bot sudah auto-stop sinyal trading baru (tapi masih hold position)
2. Manual decision:
   - **Hold position**: tunggu market recover, restart bot manual saat ready
   - **Unwind position**: manual sell di Uniswap UI atau pakai script
3. **Jangan reset emergency_stopped tanpa investigasi**:
   - Cek apakah strategi memang fail
   - Atau market regime change yang bot tidak handle
4. Setelah resolve, edit `swing_state.json` set `emergency_stopped: false`
5. Restart bot

---

### Scenario 5: RPC Down / Network Issue

**Symptom**: Banyak error "Cannot connect to RPC" atau "request timeout".

**Action**:
1. Cek manual: `curl https://mainnet.base.org -X POST -H "Content-Type: application/json" --data '{"jsonrpc":"2.0","method":"eth_blockNumber","params":[],"id":1}'`
2. Kalau RPC kamu (Alchemy) down:
   - Switch ke RPC alternatif: edit `.env` `RPC_HTTP_URL` ke public RPC
   - Atau setup RPC backup di config
3. Bot akan auto-retry; tapi kalau RPC down >30 menit, lebih baik stop bot manual
4. Restart setelah RPC stable

---

### Scenario 6: Gas Too High (Bot Tidak Mau Trade)

**Symptom**: Bot abort: "gas X gwei > max Y gwei".

**Action**:
1. Cek gas saat ini: lihat `monitor.bat` output (gas_gwei)
2. Base biasanya gas <0.1 gwei. Kalau >2 gwei, ada congestion ekstrem.
3. Pilihan:
   - **Tunggu**: gas biasanya turun dalam beberapa jam
   - **Naikkan threshold**: edit `.env` set `MAX_GAS_GWEI=5.0` (sementara)
   - **Kalau bot terus block, kemungkinan settings lo terlalu strict**

---

### Scenario 7: Unintended Swap (Bot Bug)

**Symptom**: Bot trade kondisi yang tidak seharusnya (mis. SELL di RSI 30 yang aneh).

**Action**:
1. **STOP bot** segera
2. Cek `swing_paper.csv` atau `live_tx_audit.csv` — detail trade
3. Cek policy state: `swing_state.json`
4. Reproduce di backtest dengan kondisi sama
5. Kalau confirmed bug:
   - File issue, document
   - Patch code, test paper, validate
   - Restart bot

---

## 🛡️ Daily Maintenance

### Routine Cek (5 menit)
- [ ] Jalankan `monitor.bat` — cek anomalies
- [ ] Cek Telegram untuk alert apapun
- [ ] Glance ke `live_tx_audit.csv` (kalau live mode)

### Weekly Cek (15 menit)
- [ ] `wallet_health.py` — verify balance
- [ ] Review `monitor_hourly.log` last 7 days
- [ ] Review trade activity vs backtest expectation

### Monthly Cek (1 jam)
- [ ] Total return vs expected
- [ ] Slippage analysis (kalau live)
- [ ] Update strategy kalau ada signal divergence

---

## 📞 Quick Reference Commands

| Action | Command |
|---|---|
| Status check | `monitor.bat` |
| Wallet health | `python -m scripts.wallet_health` |
| Stop semua | `emergency_stop.bat` |
| Restart semua | `run_all_bots.bat` |
| Cek state DCA | `type logs\accumulator_state.json` |
| Cek state Swing | `type logs\swing_state.json` |
| Cek live trades | `type logs\live_tx_audit.csv` |

---

## 📚 Related Files

- `NEXT_STEPS.md` — roadmap pengembangan
- `.env` — config (jangan commit ke git!)
- `logs/` — semua log dan state

---

## 🧪 Manual Live Swap Test (sebelum bot live)

**Sebelum aktivasi bot live mode**, validate end-to-end execution dengan
swap kecil manual. File: `scripts/manual_test_swap.py`.

### Pre-conditions
1. Wallet sudah funded di Base mainnet:
   - Min ETH: 0.01 (gas + buffer)
   - Min USDC: 5-10 (untuk test swap)
2. `TRADING_MODE=live` di `.env`
3. **Bot trading DIMATIKAN** (`emergency_stop.bat`) — jangan paralel
4. Bersedia tunggu 1-3 menit per swap

### Test Procedure

**Step 1**: Verify wallet balance
```bat
.venv\Scripts\python.exe -m scripts.wallet_health
```

**Step 2**: Dry-run BUY swap (no actual tx, just validate logic)
```bat
.venv\Scripts\python.exe -m scripts.manual_test_swap usdc-to-eth --amount 1.0 --dry-run
```

**Step 3**: Real BUY swap $1 (kalau dry-run OK)
```bat
.venv\Scripts\python.exe -m scripts.manual_test_swap usdc-to-eth --amount 1.0
```
Akan minta confirmation `yes` sebelum eksekusi tx.

**Step 4**: Cek hasil di basescan
```
https://basescan.org/address/<wallet_address>
```

**Step 5**: Real SELL swap 0.001 ETH (round-trip test)
```bat
.venv\Scripts\python.exe -m scripts.manual_test_swap eth-to-usdc --amount 0.001
```

**Step 6**: Review audit log
```bat
type logs\live_tx_audit.csv
```

### Safety Caps
- `usdc-to-eth`: max $20 per swap (refuse di atas)
- `eth-to-usdc`: max 0.01 ETH per swap (~$20)
- Slippage tolerance: 0.5% (configurable di `.env` SLIPPAGE_BPS)

### Kalau Test Gagal
Jangan langsung activate bot live. Investigasi:
1. Cek tx hash di basescan — apa error message?
2. Cek wallet balance — apakah cukup?
3. Cek RPC URL valid (Alchemy)
4. Re-run dry-run — apakah quote works?

Resolve dulu, baru proceed.

---

## ⚠️ Important Warnings

1. **Private key di `.env` adalah uang asli kalau di-leak**. Jangan commit, jangan share screenshot, jangan bilang ke siapapun.

2. **Approval ke Uniswap router unlimited**. Kalau router exploit, semua USDC/WETH di wallet bisa drained. Mitigation: cek revoke.cash sebulan sekali.

3. **Bot tidak punya circuit breaker untuk volatility ekstrem**. Kalau ETH crash 50% dalam 1 hari, bot akan keep buying sampai modal habis. Manual intervention required di skenario seperti itu.

4. **Live mode butuh testing kecil dulu**. Jangan langsung deploy modal besar. Minimum: $50-100 dulu, observe 1-2 minggu.

5. **Gas reserve adalah safety net terakhir**. Kalau wallet ETH < min_eth_for_gas, bot akan abort SEMUA trade — termasuk SELL untuk emergency exit. Always topup wallet dengan ETH cukup.
