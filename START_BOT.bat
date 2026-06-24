@echo off
REM ================================================================
REM MASTER LAUNCHER - Jalankan ini saja, semua otomatis.
REM
REM Double-click atau ketik: .\START_BOT.bat di PowerShell
REM ================================================================

setlocal
cd /d "%~dp0"

echo.
echo  ============================================
echo   ETH-USDC Bot - Starting All Services
echo  ============================================
echo.

REM Kill ALL python processes dari folder ini (lebih reliable dari window title)
for /f "tokens=2" %%p in ('tasklist /FI "IMAGENAME eq python.exe" /FO CSV /NH 2^>nul ^| findstr /i "python"') do (
    taskkill /F /PID %%~p >nul 2>&1
)
timeout /t 3 /nobreak >nul

echo  [1/10] Starting Swing + Grid Bot...
start "Swing Bot ($4700)" /min cmd /c "cd /d %~dp0 && .venv\Scripts\python.exe -m src.accumulator_swing_cli paper run --eth 0 --usdc 4700"
timeout /t 3 /nobreak >nul
start "Grid Bot ($4000)" /min cmd /c "cd /d %~dp0 && .venv\Scripts\python.exe -m src.grid_cli run --usdc 4000 --grid-pct 2.0 --grids 6"
timeout /t 3 /nobreak >nul

echo  [2/10] Starting Inverse ML Scalper...
start "Inverse ML Scalper" /min cmd /k "cd /d %~dp0 && .venv\Scripts\python.exe -m src.inverse_ml_scalper"
timeout /t 5 /nobreak >nul

echo  [3/10] Starting Alert Daemon...
start "Alert Daemon" /min cmd /k "cd /d %~dp0 && .venv\Scripts\python.exe _alerts.py"
timeout /t 5 /nobreak >nul

echo  [3b/10] Starting Fast Alert Daemon (15m)...
start "Fast Alert Daemon (15m)" /min cmd /k "cd /d %~dp0 && .venv\Scripts\python.exe alerts_fast.py --interval 30 --tf 15m"
timeout /t 3 /nobreak >nul

echo  [4/10] Starting Monitor Daemon...
start "Monitor Daemon" /min cmd /k "cd /d %~dp0 && .venv\Scripts\python.exe _monitor_daemon.py"
timeout /t 3 /nobreak >nul

echo  [5/10] Starting Bottom Detector...
start "Bottom Detector" /min cmd /k "cd /d %~dp0 && .venv\Scripts\python.exe -m src.bottom_detector_cli run"
timeout /t 3 /nobreak >nul

echo  [6/10] Starting Top Detector...
start "Top Detector" /min cmd /k "cd /d %~dp0 && .venv\Scripts\python.exe -m src.top_detector_cli run"
timeout /t 3 /nobreak >nul

echo  [7/10] Starting Asset Rotation Bot...
start "Asset Rotation" /min cmd /k "cd /d %~dp0 && .venv\Scripts\python.exe -m src.asset_rotation run"
timeout /t 3 /nobreak >nul

echo  [8/10] Starting RSI+EMA Scalper...
start "RSI+EMA Scalper" /min cmd /c "cd /d %~dp0 && set TRADING_MODE=paper&& set STRATEGY=rsi_ema_scalper&& .venv\Scripts\python.exe -m src.main"
timeout /t 3 /nobreak >nul

echo  [9/10] Starting Breakout Hunter...
start "Breakout Hunter ($6000)" /min cmd /k "cd /d %~dp0 && .venv\Scripts\python.exe -m src.breakout_hunter --log-level INFO run"
echo  [10/10] Starting Swing Wrapper (profit monitor)...
start "Swing Wrapper" /min cmd /k "cd /d %~dp0 && .venv\Scripts\python.exe -m src.swing_wrapper"
timeout /t 3 /nobreak >nul
start "Snapshot Logger" /min cmd /c "snapshot_log.bat"

echo.
echo  ============================================
echo   All bots started (minimized in taskbar)
echo  ============================================
echo.
echo  Swing+Grid    : $4700 swing + $1500 grid, regime-gated
echo  Inverse ML Scalper: paper mode, invert weak signals (1h timeframe)
echo  Top Detector  : 11 altcoins, 4H boundaries
echo  Bottom Detection: 11 altcoins, 4H boundaries
echo  Asset Rotation: 11 altcoins, 25%% tranches, 4H boundaries
echo  RSI+EMA Scalp : paper mode, 5m timeframe
echo  AI Optimizer  : daily advisory (no trading)
echo  Breakout Hunter: paper mode, trend following, breakout + trailing stop
echo  Monitor       : hourly + daily summary
echo  Swing Wrapper: advisory only, profit-take alerts for swing bot
echo.
echo  Telegram alerts active.
echo  This window can be closed safely.
echo.
pause
