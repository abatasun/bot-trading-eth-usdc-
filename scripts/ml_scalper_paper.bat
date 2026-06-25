@echo off
echo ============================================================
echo   ML SCALPER - PAPER TRADING MODE (1H Timeframe)
echo ============================================================
echo.
echo   Confidence: 0.60 ^| Cooldown: 60min ^| Max trades/day: 3
echo   SL: 15%% ^| TP: 30%% ^| Max hold: 7 days ^| Regime: SMA50
echo   Timeframe: 1H ^| Ensemble: 3 models
echo   Will auto-train if model not found
echo.
echo   Press Ctrl+C to stop
echo ============================================================
echo.

cd /d "%~dp0"
.venv\Scripts\python.exe -m src.ml_scalper_cli run paper

echo.
echo Bot stopped.
pause
