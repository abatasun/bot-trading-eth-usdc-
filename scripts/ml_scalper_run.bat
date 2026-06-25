@echo off
title ML Scalper (Continuous Paper $6000)
cd /d "%~dp0"
echo [ML Scalper] Starting continuous mode (paper $6000)...
echo [ML Scalper] Trades every few minutes when ML model has high confidence
echo [ML Scalper] Press Ctrl+C to stop
echo.
.venv\Scripts\python.exe ml_scalper_loop.py
pause
