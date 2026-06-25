@echo off
REM ===============================================================
REM  RSI+EMA Scalper Launcher - ETH/USDC Base
REM  SAFETY: Script ini SELALU force PAPER mode.
REM      Meski .env punya TRADING_MODE=live, script akan override ke PAPER.
REM      Untuk live, jalankan tanpa script ini:  python -m src.main
REM ===============================================================

cd /d "%~dp0"
call .venv\Scripts\activate.bat >nul 2>&1

REM -- SAFETY LOCK ----------------------------------------------------
SET TRADING_MODE=paper
SET STRATEGY=rsi_ema_scalper

REM -- Info kalau .env punya live ------------------------------------
findstr /C:"TRADING_MODE=live" .env >nul 2>&1
if %errorlevel% equ 0 (
    echo.
    echo  [INFO] .env Anda set ke LIVE, tapi script ini FORCE PAPER mode.
    echo         Untuk LIVE, jalankan:  python -m src.main
    echo.
)

echo  ===========================================
echo   RSI+EMA Scalper  ^|  ETH/USDC  ^|  Base
echo   Mode: PAPER (safety lock aktif)
echo   Strategy: rsi_ema_scalper
echo  ===========================================
echo.

REM -- Jalankan --------------------------------------------------------
python -m src.main

pause