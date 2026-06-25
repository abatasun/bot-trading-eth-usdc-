@echo off
REM ─────────────────────────────────────────────────────────────────
REM 2-Bot Setup: Swing Accumulator ($4700) + Grid Bot ($1500)
REM Total modal: $6,200
REM
REM Swing: akumulasi ETH, beli di panic, hold di bull
REM Grid:  income saat market sideways (regime-gated, auto pause saat trending)
REM ─────────────────────────────────────────────────────────────────

setlocal
cd /d "%~dp0"

echo ===========================================================
echo  2-BOT SETUP — Modal $6,200
echo  Swing Accumulator: $4,700 (ETH accumulation)
echo  Grid Bot:          $1,500 (ranging income)
echo ===========================================================
echo.

REM Start Swing Accumulator (main strategy)
start "Swing Bot ($4700)" /min cmd /c ".venv\Scripts\python.exe -m src.accumulator_swing_cli paper run --eth 0 --usdc 4700"

timeout /t 5 /nobreak >nul

REM Start Grid Bot (regime-gated)
start "Grid Bot ($1500)" /min cmd /c ".venv\Scripts\python.exe -m src.grid_cli run --usdc 1500 --grid-pct 0.5 --grids 8"

echo.
echo Done. 2 bot aktif di taskbar (minimized).
echo  - Swing Bot: beli ETH saat panic (RSI extreme)
echo  - Grid Bot:  auto-trade saat market ranging
echo.
echo Untuk stop: tutup window masing-masing atau taskkill /F /IM python.exe
echo.
timeout /t 3 /nobreak >nul
