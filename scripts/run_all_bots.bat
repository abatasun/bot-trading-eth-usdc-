@echo off
REM ─────────────────────────────────────────────────────────────────
REM Master launcher: start 5 background bot di window terpisah.
REM
REM Bot:
REM  1. Swing accumulator paper
REM  2. DCA accumulator paper
REM  3. Snapshot logger (5-menit)
REM  4. Alert daemon (TG + popup, 1-menit)
REM  5. Monitor daemon (hourly snapshot + daily summary + anomaly alerts)
REM
REM Tiap bot di window minimized terpisah, independent dari satu sama
REM lain. Tutup masing-masing window untuk stop bot tertentu.
REM
REM File ini bisa di-shortcut ke Startup folder Windows untuk
REM auto-start saat login.
REM ─────────────────────────────────────────────────────────────────

setlocal
cd /d "%~dp0"

echo ===========================================================
echo Starting all ETH bot processes...
echo ===========================================================

REM Stagger start supaya tidak hit API rate limit serempak
start "Swing Bot"        /min cmd /c "run_swing_bot.bat"
timeout /t 5 /nobreak >nul

start "DCA Bot"          /min cmd /c "run_dca_bot.bat"
timeout /t 5 /nobreak >nul

start "Snapshot Logger"  /min cmd /c "snapshot_log.bat"
timeout /t 5 /nobreak >nul

start "Alert Daemon"     /min cmd /c "alerts.bat"
timeout /t 5 /nobreak >nul

start "Monitor Daemon"   /min cmd /c "monitor_daemon.bat"
timeout /t 5 /nobreak >nul

start "Grid Bot"         /min cmd /c "run_grid_bot.bat"

echo.
echo Done. Cek 5 window di taskbar (minimized).
echo Untuk stop salah satu, klik kanan di taskbar -> Close.
echo.
timeout /t 3 /nobreak >nul
