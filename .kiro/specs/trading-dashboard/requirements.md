# Requirements Document

## Introduction

Trading Dashboard adalah fitur web-based monitoring dan kontrol untuk sistem trading bot yang sudah berjalan. Dashboard ini terdiri dari FastAPI backend dan React frontend yang berjalan secara lokal (localhost) di mesin yang sama dengan bot. Tujuan utamanya adalah memberikan visibilitas real-time terhadap performa bot, harga ETH, sinyal trading, dan riwayat transaksi — sekaligus menyediakan kontrol start/stop untuk setiap bot. Arsitektur bersifat modular: tema terpisah, widget independen, API terpisah dari UI, dan layout berbasis konfigurasi.

Bot yang dimonitor:
- Accumulator Swing (paper trading, ETH 0.5 / USDC 2000)
- Bottom Detector Multi
- Bottom Detector Macro
- RSI Divergence (paper)
- Alerts system
- Monitor Daemon

## Glossary

- **Dashboard_Backend**: FastAPI server yang menyediakan REST API dan WebSocket untuk data bot, terletak di `src/dashboard/backend/`
- **Dashboard_Frontend**: Aplikasi React yang menampilkan UI dashboard, terletak di `src/dashboard/frontend/`
- **Bot_Manager**: Komponen backend yang membaca status dan mengontrol lifecycle (start/stop) setiap bot
- **Price_Service**: Komponen backend yang mengambil dan meng-cache data harga ETH real-time dari Binance
- **Trade_Store**: Komponen backend yang membaca riwayat trade dari file log CSV yang sudah ada
- **Alert_Store**: Komponen backend yang membaca riwayat alert dari file log yang sudah ada
- **Theme_Config**: File konfigurasi terpisah yang mendefinisikan semua warna, font, dan ukuran untuk Dark Pro theme
- **Widget**: Komponen UI independen yang menampilkan satu jenis informasi (chart, bot status, trade table, dll)
- **Layout_Config**: File konfigurasi JSON yang mendefinisikan susunan widget di dashboard
- **WebSocket_Channel**: Koneksi WebSocket untuk streaming data real-time dari backend ke frontend
- **Candlestick_Chart**: Widget chart yang menampilkan harga ETH dalam format candlestick dengan overlay indikator
- **Bot_Status_Panel**: Widget yang menampilkan status running/stopped setiap bot dengan kontrol start/stop
- **PnL_Widget**: Widget yang menampilkan profit/loss harian dan mingguan
- **Trade_Table**: Widget tabel yang menampilkan riwayat transaksi
- **Alert_History_Panel**: Widget yang menampilkan riwayat alert
- **Signal_Overlay**: Overlay pada chart yang menampilkan sinyal buy/sell dan bottom detector

## Requirements

### Requirement 1: Backend API Server

**User Story:** Sebagai trader, saya ingin backend API yang berjalan di localhost, sehingga frontend dapat mengambil data bot tanpa koneksi internet eksternal.

#### Acceptance Criteria

1.1 THE Dashboard_Backend SHALL menjalankan FastAPI server pada `localhost:8000` secara default dan menerima request dalam waktu 10 detik setelah proses dimulai.

1.2 WHEN environment variable `DASHBOARD_PORT` diset dengan nilai integer valid dalam range 1024–65535, THE Dashboard_Backend SHALL menggunakan port yang ditentukan.

1.3 THE Dashboard_Backend SHALL menyediakan endpoint `/api/health` yang mengembalikan status 200 dengan response body berisi field `status` bernilai "ok" dan field `timestamp` dalam format ISO 8601 UTC (contoh: "2024-01-15T10:30:00Z").

1.4 THE Dashboard_Backend SHALL mengaktifkan CORS untuk origin `http://localhost:3000` secara default, mengizinkan methods GET, POST, PUT, DELETE, dan OPTIONS.

1.5 IF Dashboard_Backend gagal membaca file state bot karena file tidak ditemukan, permission denied, atau konten bukan valid JSON, THEN THE Dashboard_Backend SHALL mengembalikan response error dengan status 503 dan body JSON berisi field `error` yang mengidentifikasi nama file yang bermasalah dan alasan kegagalan (not_found, permission_denied, atau invalid_json).

1.6 IF environment variable `DASHBOARD_PORT` diset dengan nilai non-integer atau di luar range 1024–65535, THEN THE Dashboard_Backend SHALL gagal start dengan exit code non-zero dan log error yang menyebutkan nilai yang diberikan beserta range yang valid.

1.7 WHEN environment variable `DASHBOARD_CORS_ORIGIN` diset, THE Dashboard_Backend SHALL menggunakan nilai tersebut sebagai allowed origin menggantikan default `http://localhost:3000`.

### Requirement 2: Real-Time Price Data via WebSocket

**User Story:** Sebagai trader, saya ingin menerima data harga ETH secara real-time, sehingga chart selalu menampilkan harga terkini tanpa perlu refresh manual.

#### Acceptance Criteria

2.1 THE Dashboard_Backend SHALL menyediakan WebSocket endpoint di `/ws/price` untuk streaming data harga ETH/USDC, mendukung maksimum 50 koneksi client secara bersamaan.

2.2 WHEN client terhubung ke WebSocket, THE Price_Service SHALL mengirim seluruh cache candlestick (hingga 500 candle terakhir) dalam format JSON array sebagai pesan pertama, kemudian mengirim data candlestick 1-menit terbaru setiap kali candle baru terbentuk.

2.3 THE Price_Service SHALL mengambil data harga dari Binance public WebSocket stream (`wss://stream.binance.com/ws/ethusdc@kline_1m`) untuk candlestick 1-menit pair ETH/USDC.

2.4 WHEN data harga baru diterima dari Binance, THE Price_Service SHALL mem-broadcast ke semua connected WebSocket clients dalam waktu maksimum 500 milidetik, dalam format JSON berisi timestamp (Unix milliseconds), open, high, low, close, dan volume.

2.5 IF koneksi ke Binance WebSocket terputus, THEN THE Price_Service SHALL melakukan reconnect otomatis dengan exponential backoff (mulai 1 detik, maksimum 60 detik) tanpa batas maksimum percobaan, dan SHALL mengirim pesan status `{"type": "status", "connected": false}` ke semua connected clients saat koneksi upstream terputus.

2.6 THE Price_Service SHALL menyimpan cache 500 candle terakhir di memori untuk dikirim ke client baru saat pertama kali connect.

2.7 IF client terhubung ke WebSocket saat koneksi ke Binance sedang terputus, THEN THE Price_Service SHALL mengirim data cache yang tersedia (jika ada) dan pesan status yang menunjukkan upstream disconnected, tanpa menolak koneksi client.

### Requirement 3: Historical Candlestick Data

**User Story:** Sebagai trader, saya ingin melihat data historis harga ETH dalam format candlestick, sehingga saya dapat menganalisis trend dan pattern.

#### Acceptance Criteria

3.1 THE Dashboard_Backend SHALL menyediakan endpoint `GET /api/candles` yang mengembalikan data candlestick historis ETH/USDC dalam format JSON array, dimana setiap candle berisi field: timestamp (Unix milliseconds), open, high, low, close, dan volume.

3.2 WHEN parameter `interval` diberikan dengan nilai valid (1m, 5m, 15m, 1h, 4h, 1d), THE Dashboard_Backend SHALL mengembalikan candle sesuai interval yang diminta. WHEN parameter `interval` tidak diberikan, THE Dashboard_Backend SHALL menggunakan default interval 1h.

3.3 IF parameter `interval` berisi nilai selain 1m, 5m, 15m, 1h, 4h, atau 1d, THEN THE Dashboard_Backend SHALL mengembalikan status 422 dengan pesan yang menyebutkan nilai yang diberikan dan daftar interval yang valid.

3.4 WHEN parameter `limit` diberikan dengan nilai antara 1 sampai 1000, THE Dashboard_Backend SHALL mengembalikan sejumlah candle yang diminta diurutkan berdasarkan timestamp ascending. WHEN parameter `limit` tidak diberikan, THE Dashboard_Backend SHALL mengembalikan 200 candle.

3.5 IF parameter `limit` bernilai kurang dari 1, lebih dari 1000, atau bukan angka valid, THEN THE Dashboard_Backend SHALL mengembalikan status 422 dengan pesan yang menyebutkan range valid (1–1000).

3.6 THE Dashboard_Backend SHALL mengambil data historis dari Binance REST API `/api/v3/klines` saat startup untuk semua 6 interval yang didukung, masing-masing sebanyak 1000 candle terakhir, dan meng-cache hasilnya di memori.

3.7 IF Binance API tidak tersedia saat request dan cache berisi data, THEN THE Dashboard_Backend SHALL mengembalikan data dari cache terakhir yang tersedia dengan header `X-Data-Stale: true`.

3.8 IF Binance API tidak tersedia dan cache kosong (misalnya startup pertama gagal), THEN THE Dashboard_Backend SHALL mengembalikan status 503 dengan pesan yang mengindikasikan data belum tersedia.

### Requirement 4: Bot Status Monitoring

**User Story:** Sebagai trader, saya ingin melihat status setiap bot (running/stopped) secara real-time, sehingga saya tahu bot mana yang aktif.

#### Acceptance Criteria

4.1 THE Dashboard_Backend SHALL menyediakan endpoint `GET /api/bots` yang mengembalikan daftar semua bot dalam format JSON array, di mana setiap entry berisi field sesuai kriteria 4.4, dengan response time maksimum 2 detik.

4.2 THE Bot_Manager SHALL mendeteksi status running/stopped setiap bot dengan memeriksa apakah proses bot sedang berjalan (process check) setiap 5 detik, sehingga perubahan status terdeteksi dalam maksimum 5 detik setelah proses berhenti atau dimulai.

4.3 WHEN status bot berubah dari running ke stopped atau sebaliknya, THE Bot_Manager SHALL mengirim update melalui WebSocket channel `/ws/bots` dalam waktu 1 detik setelah perubahan terdeteksi, berisi bot_id, status baru, dan timestamp perubahan.

4.4 THE Bot_Manager SHALL mengembalikan informasi berikut untuk setiap bot: nama, status (running/stopped), uptime dalam detik (0 jika stopped), last activity timestamp (UTC epoch seconds dari terakhir kali bot menulis ke file log-nya), dan mode (paper/live).

4.5 THE Bot_Manager SHALL memonitor 6 bot berikut: Accumulator Swing, Bottom Detector Multi, Bottom Detector Macro, RSI Divergence, Alerts, dan Monitor Daemon.

4.6 IF Bot_Manager tidak dapat menentukan status suatu bot (permission error, OS error, atau proses tidak pernah dijalankan), THEN THE Bot_Manager SHALL melaporkan status bot tersebut sebagai "unknown" dan menyertakan field `error_reason` yang menjelaskan penyebabnya.

### Requirement 5: Bot Start/Stop Control

**User Story:** Sebagai trader, saya ingin dapat menjalankan dan menghentikan bot dari dashboard, sehingga saya tidak perlu membuka terminal terpisah.

#### Acceptance Criteria

5.1 THE Dashboard_Backend SHALL menyediakan endpoint `POST /api/bots/{bot_id}/start` untuk menjalankan bot tertentu dan mengembalikan response dalam waktu maksimum 5 detik.

5.2 THE Dashboard_Backend SHALL menyediakan endpoint `POST /api/bots/{bot_id}/stop` untuk menghentikan bot tertentu dan mengembalikan response dalam waktu maksimum 15 detik (termasuk waktu tunggu graceful shutdown).

5.3 WHEN start command diterima, THE Bot_Manager SHALL menjalankan batch file yang dipetakan berdasarkan bot_id (menggunakan konfigurasi mapping bot_id ke nama file .bat yang terdaftar) sebagai subprocess, dan mencatat PID dari proses yang dijalankan.

5.4 WHEN stop command diterima, THE Bot_Manager SHALL mengirim sinyal terminasi ke proses bot dan menunggu maksimum 10 detik sebelum force kill (terminate process tree).

5.5 IF bot sudah dalam status yang diminta (start saat sudah running, stop saat sudah stopped), THEN THE Dashboard_Backend SHALL mengembalikan status 409 Conflict dengan pesan yang menyebutkan status bot saat ini dan aksi yang diminta.

5.6 THE Dashboard_Backend SHALL mengembalikan status 200 dengan response body berisi bot_id, status baru (running atau stopped), dan timestamp operasi setelah operasi start/stop berhasil.

5.7 IF bot_id yang diminta tidak terdapat dalam konfigurasi mapping bot yang terdaftar, THEN THE Dashboard_Backend SHALL mengembalikan status 404 dengan pesan yang menyebutkan bot_id tidak ditemukan.

5.8 IF subprocess gagal dijalankan (batch file tidak ditemukan, permission error, atau proses exit dalam 2 detik pertama setelah launch), THEN THE Dashboard_Backend SHALL mengembalikan status 500 dengan pesan error yang mengindikasikan alasan kegagalan start.

### Requirement 6: Profit/Loss Calculation

**User Story:** Sebagai trader, saya ingin melihat profit/loss harian dan mingguan, sehingga saya dapat mengevaluasi performa trading secara berkala.

#### Acceptance Criteria

6.1 THE Dashboard_Backend SHALL menyediakan endpoint `GET /api/pnl` yang mengembalikan P/L harian dan mingguan, dengan response berisi field: `daily_pnl` (array of objects dengan `date`, `pnl_usd`, `equity_start`, `equity_end`), `weekly_pnl` (object dengan `pnl_usd`, `equity_start`, `equity_end`, `start_date`, `end_date`), dan `data_available` (boolean).

6.2 THE Trade_Store SHALL menghitung P/L berdasarkan data trade dari semua file CSV di direktori `logs/` yang memiliki kolom `ts_utc`, `price`, `eth_balance`, dan `usdc_balance` (termasuk `accumulator_paper.csv` dan file trade CSV lain yang mengikuti format kolom tersebut).

6.3 THE Trade_Store SHALL menghitung equity pada suatu titik waktu sebagai `(eth_balance × eth_price_usd) + usdc_balance`, menggunakan harga ETH dari field `price` pada record trade terdekat sebelum atau pada titik waktu tersebut.

6.4 THE Trade_Store SHALL menghitung P/L harian sebagai selisih equity (dalam USD) antara record pertama pada hari tersebut (00:00 UTC atau trade pertama setelahnya) dan record terakhir pada hari tersebut, menggunakan zona waktu UTC.

6.5 THE Trade_Store SHALL menghitung P/L mingguan sebagai selisih equity antara record pertama pada hari Senin 00:00 UTC (atau trade pertama setelahnya dalam minggu tersebut) dan record terakhir yang tersedia dalam minggu berjalan.

6.6 WHEN parameter `days` diberikan dengan nilai integer antara 1 dan 90 (inklusif), THE Dashboard_Backend SHALL mengembalikan P/L harian untuk jumlah hari yang diminta; jika parameter tidak diberikan, default adalah 7 hari.

6.7 IF parameter `days` bernilai kurang dari 1, lebih dari 90, atau bukan integer valid, THEN THE Dashboard_Backend SHALL mengembalikan HTTP status 422 dengan pesan error yang mengidentifikasi nilai yang diberikan dan range yang valid (1–90).

6.8 IF file log trade tidak ditemukan atau direktori `logs/` tidak mengandung file CSV dengan format kolom yang sesuai, THEN THE Dashboard_Backend SHALL mengembalikan HTTP status 200 dengan `daily_pnl` sebagai array kosong, `weekly_pnl` dengan `pnl_usd: 0.0`, dan `data_available: false`.

6.9 IF suatu hari tidak memiliki record trade sama sekali, THEN THE Trade_Store SHALL melaporkan P/L 0.0 untuk hari tersebut dengan `equity_start` dan `equity_end` menggunakan nilai equity terakhir yang diketahui dari hari sebelumnya.

### Requirement 7: Trade History

**User Story:** Sebagai trader, saya ingin melihat riwayat semua transaksi dalam tabel, sehingga saya dapat mereview setiap trade yang dilakukan bot.

#### Acceptance Criteria

7.1 THE Dashboard_Backend SHALL menyediakan endpoint `GET /api/trades` yang mengembalikan riwayat trade dalam format JSON array.

7.2 THE Trade_Store SHALL membaca data trade dari semua file CSV yang memiliki kolom trade (file dengan suffix `_paper.csv`, `_trades.csv`, atau `trades_history.csv`) di direktori `logs/`.

7.3 THE Trade_Store SHALL mengembalikan setiap trade dengan field: timestamp (ISO 8601 UTC), bot_name (diturunkan dari nama file CSV sumber), action (buy/sell), price (numerik), amount (numerik), dan total_value (price × amount, numerik).

7.4 WHEN parameter `limit` diberikan dengan nilai integer antara 1 sampai 500, THE Dashboard_Backend SHALL mengembalikan maksimum sejumlah trade terbaru sesuai nilai tersebut (default 50 jika parameter tidak diberikan).

7.5 IF parameter `limit` bernilai kurang dari 1, lebih dari 500, atau bukan integer valid, THEN THE Dashboard_Backend SHALL mengembalikan response error dengan status yang mengindikasikan invalid parameter.

7.6 WHEN parameter `bot` diberikan, THE Dashboard_Backend SHALL memfilter trade berdasarkan nama bot dan mengembalikan JSON array kosong jika nama bot tidak ditemukan.

7.7 THE Trade_Store SHALL mengurutkan trade berdasarkan timestamp descending (terbaru di atas).

7.8 IF tidak ada file CSV trade yang ditemukan atau semua file kosong, THEN THE Dashboard_Backend SHALL mengembalikan JSON array kosong.

### Requirement 8: Alert History

**User Story:** Sebagai trader, saya ingin melihat riwayat semua alert yang pernah dikirim, sehingga saya dapat mereview sinyal-sinyal penting yang terdeteksi.

#### Acceptance Criteria

8.1 THE Dashboard_Backend SHALL menyediakan endpoint `GET /api/alerts` yang mengembalikan riwayat alert dalam format JSON array.

8.2 THE Alert_Store SHALL membaca data alert dari file log di direktori `logs/`.

8.3 THE Alert_Store SHALL mengembalikan setiap alert dengan field: timestamp, type (bottom_detected, macro_bottom, rsi_divergence), asset, message, dan severity (info/warning/critical).

8.4 WHEN parameter `limit` diberikan, THE Dashboard_Backend SHALL mengembalikan maksimum sejumlah alert terbaru (default 50, maksimum 200).

8.5 WHEN parameter `type` diberikan, THE Dashboard_Backend SHALL memfilter alert berdasarkan tipe.

8.6 THE Alert_Store SHALL mengurutkan alert berdasarkan timestamp descending.

### Requirement 9: Bot Parameter Settings

**User Story:** Sebagai trader, saya ingin melihat dan mengubah parameter bot dari dashboard, sehingga saya dapat melakukan tuning tanpa mengedit file .env secara manual.

#### Acceptance Criteria

9.1 THE Dashboard_Backend SHALL menyediakan endpoint `GET /api/bots/{bot_id}/config` yang mengembalikan parameter konfigurasi bot saat ini beserta metadata setiap parameter (nama, tipe, nilai saat ini, nilai default, range minimum, range maksimum, dan deskripsi maksimal 500 karakter), dengan response time maksimal 5 detik.

9.2 THE Dashboard_Backend SHALL menyediakan endpoint `PUT /api/bots/{bot_id}/config` yang menerima satu atau lebih parameter baru dalam request body (maksimal 64KB) dan menyimpannya secara atomik (semua parameter berhasil disimpan atau tidak ada yang berubah).

9.3 WHEN parameter baru diterima, THE Dashboard_Backend SHALL memvalidasi tipe data dan range setiap parameter berdasarkan metadata yang didefinisikan sebelum menyimpan, dan SHALL menolak seluruh request jika satu atau lebih parameter tidak valid.

9.4 IF parameter tidak valid (di luar range atau tipe salah), THEN THE Dashboard_Backend SHALL mengembalikan status 422 dengan response yang mencantumkan untuk setiap parameter bermasalah: nama parameter, nilai yang dikirim, alasan penolakan (tipe salah atau di luar range), dan range yang diperbolehkan.

9.5 WHEN parameter berhasil disimpan, THE Dashboard_Backend SHALL menulis perubahan ke file `.env` dan mengirim notifikasi ke bot yang bersangkutan untuk reload konfigurasi dalam waktu maksimal 10 detik sejak penyimpanan.

9.6 IF bot_id yang diminta tidak ditemukan dalam sistem, THEN THE Dashboard_Backend SHALL mengembalikan status 404 dengan pesan error yang mengindikasikan bot tidak ditemukan.

9.7 IF penulisan ke file `.env` gagal (disk penuh, permission error, atau file terkunci), THEN THE Dashboard_Backend SHALL membatalkan perubahan konfigurasi, mempertahankan nilai parameter sebelumnya, dan mengembalikan status 500 dengan pesan error yang mengindikasikan kegagalan penyimpanan.

9.8 THE Dashboard_Backend SHALL mengecualikan parameter sensitif (PRIVATE_KEY, TELEGRAM_BOT_TOKEN) dari response endpoint GET dan menolak perubahan terhadap parameter tersebut melalui endpoint PUT dengan status 403.

9.9 IF bot tidak merespons notifikasi reload dalam waktu 10 detik, THEN THE Dashboard_Backend SHALL mengembalikan response sukses untuk penyimpanan konfigurasi dengan field peringatan yang mengindikasikan bahwa bot belum mengkonfirmasi reload.

### Requirement 10: Buy/Sell Signal Overlay

**User Story:** Sebagai trader, saya ingin melihat sinyal buy/sell yang dihasilkan bot langsung di chart harga, sehingga saya dapat memvisualisasikan keputusan trading bot.

#### Acceptance Criteria

10.1 THE Dashboard_Backend SHALL menyediakan endpoint `GET /api/signals` yang mengembalikan sinyal buy/sell historis dengan maksimum 500 sinyal per response, diurutkan dari yang terbaru.

10.2 THE Dashboard_Backend SHALL membaca sinyal dari file trade history CSV bot (seperti `logs/accumulator_paper.csv`) dan file state bot (`logs/accumulator_state.json`, `logs/bottom_detector_state_eth.json`, dll), mengekstrak setiap entry yang merepresentasikan aksi buy atau sell.

10.3 THE Dashboard_Backend SHALL mengembalikan setiap sinyal dengan field: timestamp (ISO 8601 UTC), type (string: "buy" atau "sell"), price (number positif), bot_source (string identifier bot asal, misalnya "accumulator" atau "bottom_detector_eth"), dan reason (string deskripsi alasan sinyal, maksimum 200 karakter).

10.4 IF parameter `from` dan `to` diberikan sebagai Unix timestamp (integer detik sejak epoch), THEN THE Dashboard_Backend SHALL memfilter sinyal dalam rentang waktu tersebut secara inklusif pada kedua batas.

10.5 THE Signal_Overlay SHALL menampilkan marker hijau (triangle up) untuk sinyal buy dan marker merah (triangle down) untuk sinyal sell pada chart, diposisikan pada koordinat waktu dan harga sesuai data sinyal.

10.6 IF file state bot atau file trade history tidak ditemukan atau berisi format yang tidak valid, THEN THE Dashboard_Backend SHALL mengembalikan response dengan array sinyal kosong untuk sumber tersebut dan melanjutkan pemrosesan sumber data lainnya.

10.7 IF parameter `from` atau `to` bernilai negatif, non-numerik, atau `from` lebih besar dari `to`, THEN THE Dashboard_Backend SHALL mengembalikan error response dengan pesan yang mengindikasikan parameter waktu tidak valid.

### Requirement 11: Bottom Detector Signals Visualization

**User Story:** Sebagai trader, saya ingin melihat sinyal bottom detector secara visual di chart, sehingga saya dapat memahami kapan dan mengapa bottom terdeteksi.

#### Acceptance Criteria

11.1 THE Dashboard_Backend SHALL menyediakan endpoint `GET /api/signals/bottom` yang mengembalikan sinyal bottom detector (multi dan macro).

11.2 THE Dashboard_Backend SHALL membaca confluence score dari file state bottom detector di `logs/bottom_detector_state_*.json` dan `logs/macro_bottom_state_*.json`.

11.3 THE Dashboard_Backend SHALL mengembalikan setiap sinyal bottom dengan field: timestamp, asset, confluence_score, signals_detail (array of individual signal strengths), dan alert_fired (boolean).

11.4 WHEN confluence_score melebihi threshold, THE Signal_Overlay SHALL menampilkan marker khusus (diamond shape) berwarna kuning pada chart.

### Requirement 12: Dark Pro Theme

**User Story:** Sebagai trader, saya ingin tampilan dashboard bergaya Dark Pro (seperti TradingView/Binance), sehingga nyaman digunakan dalam waktu lama dan familiar dengan platform trading lain.

#### Acceptance Criteria

12.1 THE Theme_Config SHALL mendefinisikan semua warna (background, surface, text, border, profit, loss), font families, dan ukuran font dalam satu file terpisah (`src/dashboard/frontend/src/theme/theme.ts`).

12.2 THE Theme_Config SHALL menggunakan dark background dengan luminance tidak lebih dari 15% (contoh: #1a1a2e) sebagai warna utama, dan surface color dengan luminance antara 10%–20% untuk elemen card dan panel.

12.3 THE Theme_Config SHALL menggunakan warna hijau dengan hue antara 120°–160° dan saturation minimal 70% (contoh: #00c853) untuk profit, buy signal, dan indikator positif.

12.4 THE Theme_Config SHALL menggunakan warna merah dengan hue antara 0°–15° atau 345°–360° dan saturation minimal 70% (contoh: #ff1744) untuk loss, sell signal, dan indikator negatif.

12.5 THE Theme_Config SHALL mendefinisikan font stack monospace dengan urutan fallback: JetBrains Mono, Fira Code, Consolas, monospace, dan menerapkannya untuk semua angka dan data numerik.

12.6 THE Theme_Config SHALL mendefinisikan font stack sans-serif dengan urutan fallback: Inter, Roboto, system-ui, sans-serif, dan menerapkannya untuk label dan teks deskriptif.

12.7 THE Dashboard_Frontend SHALL menerapkan theme secara konsisten di seluruh widget, dimana tidak ada komponen individual yang mengandung hardcoded color values (semua referensi warna harus merujuk ke theme token).

12.8 THE Theme_Config SHALL memastikan contrast ratio minimal 4.5:1 antara teks dan background untuk teks berukuran di bawah 18px, dan minimal 3:1 untuk teks berukuran 18px atau lebih besar, sesuai WCAG 2.1 Level AA.

12.9 THE Theme_Config SHALL mendefinisikan warna teks primer dengan luminance minimal 80% (contoh: #e0e0e0 atau lebih terang) dan warna teks sekunder dengan luminance antara 50%–70% untuk label dan placeholder.

### Requirement 13: Modular Widget Architecture

**User Story:** Sebagai developer, saya ingin setiap widget sebagai komponen independen, sehingga mudah ditambah, dihapus, atau diatur ulang tanpa mempengaruhi widget lain.

#### Acceptance Criteria

13.1 THE Dashboard_Frontend SHALL mengimplementasikan setiap widget sebagai React component yang self-contained, dimana setiap widget tidak mengimpor modul atau state dari widget lain secara langsung, dan mengekspos props interface yang mencakup minimal: data source identifier, dimensi container (width dan height), dan callback untuk error reporting.

13.2 THE Dashboard_Frontend SHALL menyediakan minimal 6 widget: Candlestick_Chart, Bot_Status_Panel, PnL_Widget, Trade_Table, Alert_History_Panel, dan Signal_Overlay.

13.3 WHEN widget baru ditambahkan, THE Dashboard_Frontend SHALL memungkinkan registrasi widget hanya dengan menambahkan satu file widget baru dan satu entry pada registry, tanpa modifikasi pada source file widget yang sudah ada maupun pada core rendering logic dashboard.

13.4 THE Dashboard_Frontend SHALL menggunakan widget registry pattern dimana setiap widget mendaftarkan dirinya dengan: nama unik (string, 1–64 karakter alfanumerik dan underscore), ukuran default dalam grid units (columns: 1–12, rows: 1–8), dan daftar data dependencies berupa array of string identifier yang menunjukkan data stream yang dibutuhkan widget tersebut.

13.5 IF sebuah widget mengalami runtime error saat rendering, THEN THE Dashboard_Frontend SHALL menangkap error tersebut menggunakan error boundary, menampilkan fallback UI pada area widget yang bermasalah berisi indikasi nama widget dan pesan error, dan memastikan widget lain tetap berfungsi normal tanpa terpengaruh.

### Requirement 14: Config-Driven Layout

**User Story:** Sebagai trader, saya ingin layout dashboard dapat dikonfigurasi via file JSON, sehingga saya dapat mengatur posisi dan ukuran widget sesuai preferensi tanpa mengubah kode.

#### Acceptance Criteria

14.1 THE Layout_Config SHALL didefinisikan dalam file JSON (`src/dashboard/frontend/src/config/layout.json`) yang menentukan posisi dan ukuran setiap widget.

14.2 THE Layout_Config SHALL mendukung grid-based layout dengan kolom dan baris yang dapat dikonfigurasi.

14.3 WHEN layout.json diubah, THE Dashboard_Frontend SHALL menerapkan layout baru setelah refresh halaman.

14.4 THE Layout_Config SHALL mendefinisikan setiap widget entry dengan field: widget_id, row, col, width, height, dan visible (boolean).

14.5 IF layout.json tidak valid atau tidak ditemukan, THEN THE Dashboard_Frontend SHALL menggunakan layout default (sidebar + 2-column main area).

### Requirement 15: Sidebar Navigation

**User Story:** Sebagai trader, saya ingin sidebar navigasi untuk berpindah antar view, sehingga saya dapat mengakses berbagai informasi dengan cepat.

#### Acceptance Criteria

15.1 THE Dashboard_Frontend SHALL menampilkan sidebar navigasi di sisi kiri dengan lebar tetap.

15.2 THE Dashboard_Frontend SHALL menyediakan menu navigasi: Overview (default), Bots, Trades, Alerts, dan Settings.

15.3 WHEN menu item diklik, THE Dashboard_Frontend SHALL menampilkan view yang sesuai di main panel tanpa full page reload.

15.4 THE Dashboard_Frontend SHALL menampilkan indikator visual (highlight) pada menu item yang sedang aktif.

15.5 THE Dashboard_Frontend SHALL menampilkan status ringkas (jumlah bot running, P/L hari ini) di bagian bawah sidebar.

### Requirement 16: Candlestick Chart Widget

**User Story:** Sebagai trader, saya ingin chart candlestick interaktif dengan area chart untuk indikator, sehingga saya dapat menganalisis pergerakan harga secara visual.

#### Acceptance Criteria

16.1 THE Candlestick_Chart SHALL menampilkan data harga ETH/USDC dalam format candlestick standar (OHLC) dengan default timeframe 5-menit, dan mendukung pilihan timeframe 1m, 5m, 15m, 1H, 4H, dan 1D.

16.2 THE Candlestick_Chart SHALL menggunakan warna hijau untuk candle bullish (close > open) dan merah untuk candle bearish (close < open).

16.3 THE Candlestick_Chart SHALL mendukung zoom in/out dan pan horizontal untuk navigasi timeframe, dengan minimum 10 candles dan maksimum 500 candles terlihat pada viewport sekaligus.

16.4 THE Candlestick_Chart SHALL menampilkan volume bars di bagian bawah chart, dengan area volume menempati maksimum 20% dari total tinggi chart.

16.5 THE Candlestick_Chart SHALL mendukung overlay area chart untuk indikator EMA (periode default: 9 dan 21) dan Bollinger Bands (periode default: 20, standar deviasi: 2), dengan masing-masing indikator dapat diaktifkan atau dinonaktifkan secara independen oleh pengguna.

16.6 WHEN data real-time diterima via WebSocket, THE Candlestick_Chart SHALL memperbarui candle terakhir secara live dalam waktu maksimum 500ms dari penerimaan data, tanpa re-render seluruh chart.

16.7 THE Candlestick_Chart SHALL menampilkan crosshair dengan tooltip yang menunjukkan Open, High, Low, Close (hingga 2 desimal untuk USDC), dan Volume pada posisi cursor.

16.8 IF koneksi WebSocket terputus, THEN THE Candlestick_Chart SHALL menampilkan indikator visual bahwa data tidak real-time dan melakukan reconnect otomatis dengan interval 5 detik hingga maksimum 5 percobaan, sebelum menampilkan pesan bahwa koneksi gagal.

16.9 WHEN pengguna pertama kali membuka chart, THE Candlestick_Chart SHALL memuat dan menampilkan minimal 100 candles historis pada timeframe default sebelum chart menjadi interaktif.

### Requirement 17: Frontend Development Server

**User Story:** Sebagai developer, saya ingin frontend React yang berjalan di localhost:3000, sehingga saya dapat mengembangkan dan menguji UI secara lokal.

#### Acceptance Criteria

17.1 THE Dashboard_Frontend SHALL menggunakan React dengan TypeScript sebagai framework UI.

17.2 THE Dashboard_Frontend SHALL berjalan pada `localhost:3000` secara default.

17.3 THE Dashboard_Frontend SHALL berkomunikasi dengan Dashboard_Backend melalui REST API dan WebSocket.

17.4 THE Dashboard_Frontend SHALL menampilkan indikator koneksi (connected/disconnected) ke backend.

17.5 IF koneksi ke backend terputus, THEN THE Dashboard_Frontend SHALL menampilkan banner peringatan dan mencoba reconnect setiap 5 detik.

### Requirement 18: API-UI Separation

**User Story:** Sebagai developer, saya ingin backend dan frontend loosely coupled, sehingga keduanya dapat dikembangkan dan di-deploy secara independen.

#### Acceptance Criteria

18.1 THE Dashboard_Backend SHALL mendefinisikan API contract melalui OpenAPI/Swagger schema yang tersedia di `/docs`.

18.2 THE Dashboard_Backend SHALL tidak mengandung kode frontend atau template HTML.

18.3 THE Dashboard_Frontend SHALL tidak mengandung logic bisnis atau akses langsung ke file system.

18.4 THE Dashboard_Frontend SHALL mengakses semua data melalui API endpoints yang terdefinisi.

18.5 THE Dashboard_Backend SHALL mengembalikan semua response dalam format JSON dengan content-type `application/json`.

### Requirement 19: Startup dan Deployment Lokal

**User Story:** Sebagai trader, saya ingin menjalankan dashboard dengan satu command, sehingga tidak perlu setup yang rumit.

#### Acceptance Criteria

19.1 THE Dashboard_Backend SHALL dapat dijalankan dengan command `python -m src.dashboard.backend.main`.

19.2 THE Dashboard_Frontend SHALL dapat dijalankan dengan command `npm start` dari direktori frontend.

19.3 THE Dashboard_Backend SHALL menyediakan batch file `dashboard.bat` di root project untuk menjalankan backend dan frontend secara bersamaan.

19.4 WHEN dashboard.bat dijalankan, THE Dashboard_Backend SHALL memverifikasi bahwa dependencies terinstall sebelum memulai server.

19.5 IF dependencies belum terinstall, THEN THE Dashboard_Backend SHALL menampilkan pesan error yang jelas dengan instruksi instalasi.

### Requirement 20: Error Handling dan Resilience

**User Story:** Sebagai trader, saya ingin dashboard tetap berfungsi meskipun ada komponen yang error, sehingga saya tidak kehilangan visibilitas terhadap bot yang masih berjalan.

#### Acceptance Criteria

20.1 IF satu widget gagal memuat data (request timeout melebihi 10 detik atau menerima HTTP error response 4xx/5xx), THEN THE Dashboard_Frontend SHALL menampilkan pesan error di widget tersebut yang mengindikasikan sumber data yang gagal, tanpa mempengaruhi rendering atau fungsionalitas widget lain.

20.2 IF Dashboard_Backend tidak dapat membaca file log tertentu, THEN THE Dashboard_Backend SHALL mengembalikan HTTP 200 dengan data parsial yang tersedia beserta field `errors` berisi array yang mencantumkan path file yang gagal dan alasan kegagalan untuk setiap file.

20.3 WHEN WebSocket connection terputus, THE Dashboard_Frontend SHALL menampilkan indikator status "reconnecting" dan mencoba ulang koneksi menggunakan exponential backoff mulai dari 1 detik hingga maksimum 30 detik antara percobaan, tanpa batas maksimum jumlah percobaan.

20.4 THE Dashboard_Backend SHALL mengembalikan data yang konsisten (tidak tercampur antara state lama dan baru) ketika menerima concurrent requests pada pembacaan file state yang sama, mendukung hingga 50 request simultan.

20.5 IF bot process check gagal (permission error atau OS error), THEN THE Bot_Manager SHALL melaporkan status bot sebagai "unknown" dengan field `error_reason` yang mengindikasikan jenis kegagalan, alih-alih crash atau mengembalikan error response.

20.6 WHILE WebSocket connection terputus lebih dari 30 detik, THE Dashboard_Frontend SHALL menampilkan indikator visual pada setiap widget yang datanya bergantung pada WebSocket, menunjukkan bahwa data yang ditampilkan mungkin tidak terkini beserta timestamp update terakhir yang berhasil.

20.7 WHEN WebSocket connection berhasil tersambung kembali setelah terputus, THE Dashboard_Frontend SHALL menghapus indikator "reconnecting" dan memuat ulang data terbaru dari backend untuk semua widget yang aktif.
