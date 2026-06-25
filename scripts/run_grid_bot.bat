@echo off
REM Grid Trading Bot — regime-gated (only trades in ranging market)
setlocal
cd /d "%~dp0"

set STARTUP_USDC=1500

title Grid Trading Bot (Regime-Gated)

echo ============================================================
echo  Grid Trading Bot — Regime-Gated
echo ============================================================
echo  CWD     : %CD%
echo  Modal   : $%STARTUP_USDC% USDC (init only)
echo  Grid    : 0.5%% x 8 levels
echo  Active  : ONLY when market is RANGING
echo  Stop    : Ctrl+C atau tutup window ini
echo ============================================================
echo.

:loop
.venv\Scripts\python.exe -m src.grid_cli run --usdc %STARTUP_USDC% --grid-pct 0.5 --grids 8

set EXITCODE=%ERRORLEVEL%
if "%EXITCODE%"=="0" goto :end
if "%EXITCODE%"=="1" goto :end

echo [auto-restart] Restart dalam 10 detik...
timeout /t 10 /nobreak >nul
goto :loop

:end
echo Bot keluar bersih.
pause
