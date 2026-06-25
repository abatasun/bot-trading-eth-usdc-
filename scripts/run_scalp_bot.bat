@echo off
REM ─────────────────────────────────────────────────────────────────
REM Scalp Accumulator paper bot — paralel dengan swing + DCA.
REM
REM Strategi: RSI(7) + VWAP + momentum di TF 5m.
REM Poll setiap 5 menit. State: logs\scalp_state.json
REM
REM Tujuan: paper comparison vs swing. Lihat mana yang lebih baik
REM di data live sebelum commit ke production.
REM ─────────────────────────────────────────────────────────────────

setlocal
cd /d "%~dp0"

set STARTUP_ETH=0.5
set STARTUP_USDC=2000

title Scalp Accumulator Paper Bot

echo ============================================================
echo  Scalp Accumulator — Paper Trading (5m TF)
echo ============================================================
echo  CWD     : %CD%
echo  Modal   : %STARTUP_ETH% ETH + $%STARTUP_USDC% (init only)
echo  TF      : 5m | Poll: 300s
echo  Stop    : Ctrl+C atau tutup window ini
echo ============================================================
echo.

:loop
.venv\Scripts\python.exe -m src.accumulator_scalp_cli paper run --eth %STARTUP_ETH% --usdc %STARTUP_USDC%

set EXITCODE=%ERRORLEVEL%
echo.
echo [auto-restart] Scalp bot exit code %EXITCODE%.
if "%EXITCODE%"=="0" goto :end
if "%EXITCODE%"=="1" goto :end

echo [auto-restart] Restart dalam 10 detik...
timeout /t 10 /nobreak >nul
goto :loop

:end
echo.
echo Scalp bot keluar bersih.
pause
