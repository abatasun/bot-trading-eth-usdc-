# Bot Trading ETH/USDC (Base + Uniswap V3)

Bot Python async untuk pasangan **ETH/USDC** di **Base Mainnet**, eksekusi melalui **Uniswap V3 SwapRouter02**, data OHLCV dari **GeckoTerminal** atau **DexScreener**, dengan mode **paper** / **live**, manajemen risiko, logging CSV, notifikasi **Telegram**, dashboard terminal (**Rich**), WebSocket auto-reconnect, retry transaksi, dan modul **backtest** sederhana.

## Peringatan

Perdagangan kripto berisiko tinggi. Kode ini bersifat edukatif dan “production-oriented” secara struktur, tetapi **belum audit keamanan**. Uji di paper mode dan dengan nominal kecil. Anda bertanggung jawab penuh atas dana dan konfigurasi RPC/kunci privat.

## Fitur utama

- Strategi: tren 4H + pullback ke EMA20 pada 1H, RSI(14), volume, filter volatilitas/volume/gas, konfirmasi anti fake breakout.
- Risiko: maks. 1% risiko per trade (target), SL 1,5%, TP 3%, trailing setelah +1%, maks. 3 posisi terbuka, cooldown setelah 2 loss beruntun.
- Eksekusi: slippage maks. 0,5% (50 bps), estimasi gas & **pembatalan logika** jika gas di atas ambang, retry transaksi dengan backoff.
- Paper / live, histori trade & event ke CSV, Telegram (buy/sell/error/PnL).

## Instalasi lokal

```bash
cd eth-usdc-base-bot
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
# Edit .env — wajib isi RPC_HTTP_URL, POOL_ADDRESS, TRADING_MODE
```

Jalankan bot (paper default):

```bash
python -m src.main
```

Dengan dashboard:

```bash
python -m src.main --dashboard
```

Tanpa WebSocket (jika RPC WSS tidak mendukung `eth_subscribe`):

```bash
python -m src.main --no-ws
```

Backtest cepat pada data terbaru:

```bash
python -m src.backtest_cli
```

## Konfigurasi penting

| Variabel | Keterangan |
|----------|------------|
| `TRADING_MODE` | `paper` atau `live` |
| `RPC_HTTP_URL` / `RPC_WSS_URL` | Disarankan Alchemy/Infura untuk WSS stabil |
| `PRIVATE_KEY` | Hanya untuk `live`; jangan pernah di-commit |
| `POOL_ADDRESS` | Pool WETH/USDC likuid (mis. 0.05%) di Base — verifikasi di GeckoTerminal/BaseScan |
| `POOL_FEE` | `500` = 0,05%, `3000` = 0,3% |
| `OHLCV_PROVIDER` | `geckoterminal` atau `dexscreener` |
| `MIN_VOLUME_USD_1H` | Sesuaikan jika satuan volume API bukan USD |

## Deploy di VPS Ubuntu (24/7)

1. **Server**: Ubuntu 22.04/24.04, akses SSH, opsional firewall (buka hanya SSH).

2. **Dependensi sistem**:

```bash
sudo apt update && sudo apt install -y python3.12-venv python3-pip git
```

3. **Clone / salin proyek** ke `/opt/eth-usdc-base-bot`, buat venv, install requirements seperti di atas.

4. **Environment**: salin `.env`, isi RPC berbayar, `PRIVATE_KEY` hanya di server, `chmod 600 .env`.

5. **systemd** — buat `/etc/systemd/system/eth-base-bot.service`:

```ini
[Unit]
Description=ETH USDC Base Trading Bot
After=network-online.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/opt/eth-usdc-base-bot
Environment=PYTHONUNBUFFERED=1
ExecStart=/opt/eth-usdc-base-bot/.venv/bin/python -m src.main --no-ws
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

Aktifkan:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now eth-base-bot
journalctl -u eth-base-bot -f
```

Gunakan `--dashboard` hanya jika ada TTY; untuk server headless biasanya **tanpa** `--dashboard`.

6. **Keamanan**: VPS terpisah untuk bot, rotasi kunci jika bocor, batasi saldo hot wallet, pertimbangkan multisig untuk treasury.

## Arsitektur modul

- `src/config.py` — konfigurasi pydantic-settings.
- `src/data/ohlcv.py` — GeckoTerminal / DexScreener.
- `src/strategy/` — logika sinyal.
- `src/risk/` — ukuran posisi, TP/SL/trailing, cooldown.
- `src/execution/` — Web3, Uniswap V3, paper broker.
- `src/infra/` — CSV, Telegram, WebSocket reconnect.
- `src/dashboard/` — UI terminal Rich.
- `src/backtest/` — simulasi historis sederhana.

## Catatan teknis Base / Uniswap

- Router: `SwapRouter02` Base `0x2626664c2603336E57B271c5C0b26F421741e481`.
- Quoter: jika call gagal, bot memakai estimasi dari harga spot (OHLCV) untuk `amountOutMinimum` — tetap waspada terhadap slippage nyata.
- RPC publik bisa rate-limit; gunakan provider berbayar untuk produksi.

## Lisensi

Gunakan dan modifikasi sesuai kebutuhan Anda; tanpa jaminan apa pun.


## Swing Accumulator (ETH stacking)

Selain bot trading swing biasa (di `src/main.py` yang fokus ke USD PnL) dan accumulator DCA (di `src/accumulator_cli.py` yang hanya beli), repo ini juga menyediakan **swing accumulator** — bot rebalance two-way yang fokus untuk **menambah jumlah ETH dari waktu ke waktu**, bukan profit USD.

Filosofi: jual ETH saat market euphoric/overextended → beli kembali saat panic pullback. Karena harga jual lebih tinggi dari harga beli, jumlah ETH bertambah meskipun nilai USD-nya bisa fluktuatif.

### Komponen

- `src/accumulator_swing/policy.py` — pure logic sinyal SELL/BUY (RSI, EMA100/200, ATR spike, BB, volume).
- `src/accumulator_swing/backtest.py` — backtest dengan metrik denominasi ETH (initial vs final ETH, growth %, vs HODL baseline).
- `src/accumulator_swing/runner.py` — runner async untuk paper & live.
- `src/accumulator_swing/state_store.py` — persistensi state JSON (cooldown, tranche counter, emergency stop).
- `src/accumulator_swing_cli.py` — CLI gabungan.

### Sinyal singkat

**SELL (distribution)** — semua syarat di bar 1H terakhir:
- RSI ≥ 75
- close di atas Upper Bollinger Band
- volume spike ≥ 1.5× MA20
- close ≥ EMA50 × 1.06 (terlalu jauh dari mean)
- ATR spike ≤ 2.5× (jangan jual saat panic dump abnormal)

**BUY (re-accumulation)** — semua syarat di bar 1H terakhir:
- RSI ≤ 30
- close ≤ EMA50 × 0.97
- ATR spike di rentang 1.5×–3.5× (panic terkonfirmasi tapi bukan flash-crash)
- volume recovery ≥ 1.2× MA20
- bullish rejection candle (toggleable)
- close < EMA50 × 1.08 (anti-FOMO)

Trend filter EMA100/EMA200 di 4H mengkonfigurasi: bullish → mode normal, bearish → ukuran buy diperkecil (atau diblokir total via `SWING_BEARISH_BLOCK_BUY=true`).

### CLI quickstart

```bash
# Backtest pada 2000 candle 1H + 4H, modal awal 0.5 ETH + 2000 USDC
python -m src.accumulator_swing_cli backtest --eth 0.5 --usdc 2000 --limit 2000

# Paper trading (loop tiap 1 jam, persist state)
python -m src.accumulator_swing_cli paper run --usdc 6300

# 1 tick paper (cocok untuk cron)
python -m src.accumulator_swing_cli paper tick --usdc 6300

# Status state
python -m src.accumulator_swing_cli status

# Walk-forward 5 fold (validasi anti-overfit)
python -m src.accumulator_swing_cli walk-forward --folds 5 --limit 2000

# Monte Carlo 1000 shuffle (uji robustness vs sequencing)
python -m src.accumulator_swing_cli monte-carlo --runs 1000 --limit 2000

# Grid-search ringan parameter penting
python -m src.accumulator_swing_cli optimize --limit 2000

# Live (HATI-HATI: butuh PRIVATE_KEY + RPC)
python -m src.accumulator_swing_cli live run
```

### Live mode

Memerlukan `.env` dengan `PRIVATE_KEY`, `RPC_HTTP_URL`, dan saldo ETH (untuk gas) + ETH/USDC awal di wallet. Eksekusi via `UniswapV3Executor` yang sudah ada — `exactInputSingle` dengan `QuoterV2` untuk slippage protection, retry, dan gas guard. Saat sinyal SELL, bot melakukan WETH wrap → swap → keep USDC. Saat BUY, swap USDC → WETH → unwrap.

CLI `live run` akan minta konfirmasi `i agree` sebelum mulai. Pakai `--yes` untuk skip prompt (mis. systemd service).

### Verdict & metrik

Backtest melaporkan:
- **eth_growth_pct** (paling penting): % pertumbuhan ETH dari modal awal.
- **eth_growth_vs_hodl_pct**: selisih relatif vs jika modal awal langsung lump-sum di-HODL.
- profit factor, win rate, expectancy USD per round-trip.
- max drawdown (mark-to-market USD).
- Sharpe proxy, total fees.

Strategi sukses jika `eth_growth_pct > 0` DAN `eth_growth_vs_hodl_pct > 0` — yaitu menambah ETH lebih banyak dari sekadar HODL. Validasi dengan walk-forward + Monte Carlo sebelum dipakai live.

### Catatan keamanan

- File `.env` di repo ini berisi nilai contoh — **jangan pernah commit private key sungguhan**.
- Backtest pakai data publik (CoinGecko / GeckoTerminal); tidak menyentuh wallet.
- Paper mode tidak pernah memanggil RPC `send_raw_transaction`.
- Live mode validasi chain id (Base 8453) sebelum loop dimulai.


## Telegram Notifications

Swing accumulator runner mengirim notifikasi otomatis saat:
- Bot start / stop
- BUY tereksekusi (paper atau live)
- SELL tereksekusi
- Error tick (mis. RPC down, tx revert)
- Emergency stop terpicu

### Setup

1. Buka Telegram, chat dengan **@BotFather**, ketik `/newbot`, ikuti instruksi. Anda dapat **bot token**.
2. Chat dengan **@userinfobot** untuk dapat **chat_id** Anda (numeric).
3. Tambah ke `.env`:
   ```env
   TELEGRAM_BOT_TOKEN=8123:AAA-your-token-here
   TELEGRAM_CHAT_ID=123456789
   ```
4. Restart bot. Akan ada `[INFO] Swing accumulator started` di Telegram.

Kalau token/chat_id kosong, bot tetap jalan normal — sekedar tanpa notifikasi.

## Plotting Equity Curve

Untuk visualisasi performa, command `plot` menghasilkan PNG 3-panel:
- Harga ETH dengan marker SELL (▼) dan BUY (▲)
- Equity USD curve dengan annotasi peak/trough/drawdown
- ETH balance accumulation over time

```bash
# Plot dari backtest (recompute fresh)
python -m src.accumulator_swing_cli plot --source backtest --eth 0.5 --usdc 2000 --out logs/plot.png

# Plot dari log paper trading (riwayat real)
python -m src.accumulator_swing_cli plot --source paper --out logs/plot_paper.png

# Dengan parameter override
python -m src.accumulator_swing_cli plot --source backtest --eth 0.5 --usdc 2000 \
    --sell-rsi 70 --buy-rsi 35 --out logs/plot_aggressive.png
```

Output PNG tersimpan di path `--out` (default `logs/swing_plot.png`). Buka pakai image viewer Windows mana pun.
