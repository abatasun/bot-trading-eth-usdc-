@echo off
title RSI Divergence Bot - Single Tick
cd /d "%~dp0"
echo [RSI Divergence] Running single tick...
.venv\Scripts\python.exe -m src.rsi_divergence_cli paper tick
pause
