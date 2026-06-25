@echo off
REM ─────────────────────────────────────────────────────────────────
REM Run swing-accumulator paper bot.
REM
REM File ini bisa dijalankan langsung (double-click) atau lewat
REM auto-start Windows. State file di logs\swing_state.json akan
REM persist, sehingga restart aman tanpa kehilangan saldo paper.
REM
REM Edit ETH/USDC awal di baris STARTUP_ETH dan STARTUP_USDC
REM bawah ini bila perlu — nilai itu hanya dipakai SEKALI saat init,
REM diabaikan kalau state file sudah ada.
REM ─────────────────────────────────────────────────────────────────

setlocal

REM Cd ke direktori script ini (works walaupun di-launch dari folder lain)
cd /d "%~dp0"

REM Modal awal — diabaikan kalau state file sudah ada
set STARTUP_ETH=0.5
set STARTUP_USDC=2000

REM Title window biar mudah dikenali di taskbar
title Swing Accumulator Paper Bot

echo ============================================================
echo  Swing Accumulator — Paper Trading
echo ============================================================
echo  CWD     : %CD%
echo  Modal   : %STARTUP_ETH% ETH + $%STARTUP_USDC% (init only)
echo  Stop    : Ctrl+C atau tutup window ini
echo ============================================================
echo.

REM Auto-restart loop: kalau bot crash, tunggu 10 detik lalu start lagi.
:loop
.venv\Scripts\python.exe -m src.accumulator_swing_cli paper run --eth %STARTUP_ETH% --usdc %STARTUP_USDC%

set EXITCODE=%ERRORLEVEL%
echo.
echo [auto-restart] Bot berhenti dengan exit code %EXITCODE%.

REM Exit code 0 atau 1 (Ctrl+C/clean stop) = jangan restart.
if "%EXITCODE%"=="0" goto :end
if "%EXITCODE%"=="1" goto :end

echo [auto-restart] Restart dalam 10 detik (Ctrl+C untuk batal)...
timeout /t 10 /nobreak >nul
goto :loop

:end
echo.
echo Bot keluar bersih. Window bisa ditutup.
pause
