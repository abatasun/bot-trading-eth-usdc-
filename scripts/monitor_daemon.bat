@echo off
REM ─────────────────────────────────────────────────────────────────
REM Monitor Daemon: snapshot hourly + daily summary + anomaly alerts.
REM
REM Channel notifikasi: Telegram (kalau token di .env).
REM Polling interval: 5 menit (untuk anomaly check).
REM
REM Tutup window untuk stop.
REM ─────────────────────────────────────────────────────────────────

setlocal
cd /d "%~dp0"
title Monitor Daemon

echo ============================================================
echo  Monitor Daemon - Bot Health & Performance Tracker
echo ============================================================
echo  CWD      : %CD%
echo  Hourly   : snapshot ke logs\monitor_hourly.log
echo  Daily    : 00:05 UTC, kirim Telegram + tulis logs\monitor_daily_summary.txt
echo  Anomaly  : check tiap 5 menit, alert ke Telegram
echo  Stop     : Ctrl+C atau tutup window ini
echo ============================================================
echo.

:loop
.venv\Scripts\python.exe _monitor_daemon.py

set EXITCODE=%ERRORLEVEL%
echo.
echo [auto-restart] Monitor daemon berhenti dengan exit code %EXITCODE%.

if "%EXITCODE%"=="0" goto :end
if "%EXITCODE%"=="1" goto :end

echo [auto-restart] Restart dalam 10 detik (Ctrl+C untuk batal)...
timeout /t 10 /nobreak >nul
goto :loop

:end
echo.
echo Monitor daemon keluar bersih. Window bisa ditutup.
pause
