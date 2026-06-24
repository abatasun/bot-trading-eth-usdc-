# Telegram Notification Setup

Panduan singkat untuk dapat notifikasi di Telegram saat bot trade pertama, error, atau emergency stop.

## Step 1 — Buat bot Telegram

1. Buka Telegram, cari **@BotFather**
2. Kirim `/newbot`
3. Beri nama bot, mis. `MyEthSwingBot`
4. Beri username (harus berakhir `bot`), mis. `my_eth_swing_bot`
5. BotFather akan memberikan **token** seperti:
   ```
   8123456789:AAFqxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
   ```
6. **Copy token** ini (jangan share ke siapa-siapa)

## Step 2 — Cari Chat ID Anda

1. Cari **@userinfobot** di Telegram
2. Kirim apa saja (mis. `/start`)
3. Bot akan reply dengan info Anda termasuk **Id**:
   ```
   Id: 123456789
   ```
4. **Copy Id** ini — itu chat_id Anda

## Step 3 — Aktifkan bot Telegram Anda

**Penting:** sebelum bot bisa kirim pesan, Anda harus **start chat dulu**:

1. Buka chat dengan bot Anda (cari username yang Anda buat di Step 1)
2. Klik **Start** atau kirim `/start`
3. Sekarang bot punya izin mengirim pesan ke Anda

## Step 4 — Update `.env`

Edit file `.env` di root project, isi:

```env
TELEGRAM_BOT_TOKEN=8123456789:AAFqxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
TELEGRAM_CHAT_ID=123456789
```

Ganti dengan nilai dari Step 1 dan Step 2.

## Step 5 — Restart paper trading

Stop bot lama (Ctrl+C di terminal yang menjalankannya), lalu start ulang:

```cmd
.venv\Scripts\python.exe -m src.accumulator_swing_cli paper run --eth 0.5 --usdc 2000
```

Saat mulai, log akan menunjukkan:

```
Telegram notifications enabled.
```

Dan Anda akan dapat notifikasi pertama di Telegram:

```
[INFO] Swing accumulator started (mode=paper, poll=3600s)
```

## Notifikasi yang akan Anda terima

| Event | Format |
|---|---|
| Bot start | `[INFO] Swing accumulator started ...` |
| BUY signal trigger | `[BUY] [PAPER] $X.XX -> Y.YYYY ETH @ $Z.ZZ` |
| SELL signal trigger | `[SELL] [PAPER] X.XXXX ETH @ $Y.YY` |
| Error | `[ERROR] Tick error: ...` |
| Emergency stop | `[ERROR] EMERGENCY STOP: ...` |
| Bot stop | `[INFO] Swing accumulator stopped.` |

## Troubleshooting

**Tidak dapat notifikasi sama sekali**:
- Cek log bot: harus tertulis `Telegram notifications enabled.`
- Pastikan Anda sudah `/start` chat dengan bot Anda di Step 3
- Cek `.env` tidak ada spasi sebelum/sesudah `=`

**Test manual** kalau curiga ada masalah token/chat:

Buka browser, ganti TOKEN dan CHAT_ID:
```
https://api.telegram.org/bot<TOKEN>/sendMessage?chat_id=<CHAT_ID>&text=hello
```
Kalau muncul JSON `{"ok":true,...}`, token & chat_id valid.

## Keamanan

- **Jangan commit `.env`** ke git. File `.gitignore` harus include `.env`
- Token Telegram bocor = orang lain bisa kirim pesan via bot Anda (tapi tidak bisa baca chat Anda)
- Chat ID adalah ID numerik, bukan informasi sensitif

## Disable Telegram

Cukup kosongkan kedua field di `.env`:
```env
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=
```

Bot akan log: `Telegram notifications disabled (token/chat_id kosong).`
