@echo off
echo === ML Scalper: Walk-Forward Backtest ===
python -m src.ml_scalper_cli backtest --days 90 %*
pause
