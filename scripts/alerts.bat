@echo off
REM ─────────────────────────────────────────────────────────────────
REM Alert Daemon: pantau indikator swing & kirim notifikasi
REM saat kondisi mendekati trigger BUY/SELL.
REM
REM Channel: Telegram + Windows popup (toast/MessageBox)
REM Poll interval: 60 detik
REM Rate-limit: 1 alert per kondisi per 30 menit
REM
REM Tutup window ini untuk stop alert daemon.
REM ─────────────────────────────────────────────────────────────────

setlocal
cd /d "%~dp0"

title Alert Daemon

echo ============================================================
echo  Alert Daemon — Swing Indicator Monitor
echo ============================================================
echo  CWD      : %CD%
echo  Interval : 60 detik
echo  Telegram : aktif (jika token di .env)
echo  Popup    : aktif
echo  Stop     : Ctrl+C atau tutup window ini
echo ============================================================
echo.

:loop
.venv\Scripts\python.exe _alerts.py --interval 60

set EXITCODE=%ERRORLEVEL%
echo.
echo [auto-restart] Alert daemon berhenti dengan exit code %EXITCODE%.

if "%EXITCODE%"=="0" goto :end
if "%EXITCODE%"=="1" goto :end

echo [auto-restart] Restart dalam 10 detik (Ctrl+C untuk batal)...
timeout /t 10 /nobreak >nul
goto :loop

:end
echo.
echo Alert daemon keluar bersih. Window bisa ditutup.
pause
