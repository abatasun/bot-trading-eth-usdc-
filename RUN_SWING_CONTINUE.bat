@echo off
   cd /d "C:\Users\akunp\.cursor\projects\empty-window\eth-usdc-base-bot"
   echo ============================================
   echo   SWING ACCUMULATOR - PAPER MODE
   echo   Melanjutkan dari state $4,700
   echo   Jangan tutup window ini!
   echo ============================================
   echo.
   .venv\Scripts\python.exe -m src.accumulator_swing_cli paper run --eth 0 --usdc 6000 --sell-rsi 65 --buy-rsi 40 --sell-tranche-pct 0.40 --buy-tranche-pct 0.45 --buy-dist-ema -2.0 --buy-skip-rejection --shallow-rsi 50 --shallow-dist-ema -0.5 --max-trades-day 15
   pause