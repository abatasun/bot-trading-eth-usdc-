@echo off
title RSI Divergence Bot (Paper)
cd /d "%~dp0"
echo [RSI Divergence] Starting paper mode...
echo [RSI Divergence] 5-min timeframe, divergence detection
echo [RSI Divergence] Press Ctrl+C to stop
echo.
.venv\Scripts\python.exe -m src.rsi_divergence_cli paper run
pause
