@echo off
REM ─────────────────────────────────────────────────────────────────
REM DCA Accumulator paper bot — paralel dengan swing bot.
REM
REM Aturan beli:
REM  - Weekly $200/minggu (DCA tetap)
REM  - Dip 6% dalam 24 jam → +$300 buy
REM  - Drawdown 12% dari ATH 30 hari → +$500 buy
REM
REM State file logs\accumulator_state.json (terpisah dari swing).
REM Tutup window untuk berhenti. State persist, restart aman.
REM ─────────────────────────────────────────────────────────────────

setlocal
cd /d "%~dp0"

set STARTUP_USDC=3146

title DCA Accumulator Paper Bot

echo ============================================================
echo  DCA Accumulator — Paper Trading
echo ============================================================
echo  CWD     : %CD%
echo  Modal   : $%STARTUP_USDC% USDC (init only)
echo  Stop    : Ctrl+C atau tutup window ini
echo ============================================================
echo.

:loop
.venv\Scripts\python.exe -m src.accumulator_paper run ^
    --usdc %STARTUP_USDC% ^
    --weekly-usd 200 ^
    --dip-pct 6 --dip-usd 300 ^
    --dd-pct 12 --dd-usd 500 ^
    --poll-seconds 3600

set EXITCODE=%ERRORLEVEL%
echo.
echo [auto-restart] DCA bot berhenti dengan exit code %EXITCODE%.
if "%EXITCODE%"=="0" goto :end
if "%EXITCODE%"=="1" goto :end

echo [auto-restart] Restart dalam 10 detik (Ctrl+C untuk batal)...
timeout /t 10 /nobreak >nul
goto :loop

:end
echo.
echo DCA Bot keluar bersih. Window bisa ditutup.
pause
