@echo off
REM ================================================================
REM  Breakout Hunter Bot — Windows launcher
REM  Paper mode, ETHUSDT 1H, $6,000 capital
REM ================================================================

setlocal
cd /d "%~dp0"

echo.
echo  [Breakout Hunter] Starting paper mode...
echo.

start "Breakout Hunter ($6000)" /min cmd /k "cd /d %~dp0 && .venv\Scripts\python.exe -m src.breakout_hunter --log-level INFO run"

echo  Breakout Hunter started (minimized).
timeout /t 2 /nobreak >nul