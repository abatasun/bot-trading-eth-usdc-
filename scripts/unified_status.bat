@echo off
title Bot Status Dashboard
color 0B

cd /d "%~dp0"

echo.
echo  ============================================================
echo    BOT STATUS DASHBOARD - ETH/USDC Base Bot
echo  ============================================================
echo.

:: Aktifkan virtual environment
if exist ".venv\Scripts\activate.bat" (
    call .venv\Scripts\activate.bat
) else (
    echo [WARNING] Virtual environment tidak ditemukan di .venv\
)

:: Cek argument
if "%1"=="--refresh" (
    echo  Mode: Auto-refresh tiap %2 detik
    python -m src.dashboard.unified_status --refresh %2
) else if "%1"=="--json" (
    python -m src.dashboard.unified_status --json
) else if "%1"=="--help" (
    echo.
    echo  Cara pakai:
    echo    unified_status.bat              -- tampil sekali
    echo    unified_status.bat --refresh 5  -- auto-refresh tiap 5 detik
    echo    unified_status.bat --json       -- output JSON
    echo.
) else (
    python -m src.dashboard.unified_status
)

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ERROR] Dashboard gagal dijalankan. Cek log di atas.
    pause
)
