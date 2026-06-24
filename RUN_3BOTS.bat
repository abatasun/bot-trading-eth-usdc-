@echo off
cd /d "C:\Users\akunp\.cursor\projects\empty-window\eth-usdc-base-bot"
set PYTHONPATH=%CD%
echo [1/3] Launching Swing Accumulator...
start "Swing Accumulator" cmd /k ".venv\Scripts\python.exe -m src.accumulator_swing_cli paper run --usdc 6000"
echo [2/3] Launching Asset Rotation...
start "Asset Rotation" cmd /k ".venv\Scripts\python.exe -m src.asset_rotation run"
echo [3/3] Launching Breakout Hunter...
start "Breakout Hunter" cmd /k ".venv\Scripts\python.exe -m src.breakout_hunter run"
echo.
echo All 3 bots launched! Close this window when ready.
pause
