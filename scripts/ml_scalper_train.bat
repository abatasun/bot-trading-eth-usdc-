@echo off
echo === ML Scalper: Training Model ===
echo   Fetching 210 days of 1h data (~5040 candles)...
python -m src.ml_scalper_cli train --days 210 %*
pause
