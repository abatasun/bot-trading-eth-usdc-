@echo off
title Inverse ML Scalper (PAPER MODE)
cd /d "%~dp0"
echo [Inverse ML Scalper] Starting independent bot...
echo Data: logs\inverse_ml_state.json + logs\inverse_ml_trades.csv
echo.
.venv\Scripts\python.exe -m src.inverse_ml_scalper
pause
