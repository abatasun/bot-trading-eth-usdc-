@echo off
title Phase 2 Evaluation Report
color 0B

cd /d "%~dp0"

echo.
echo  ============================================================
echo    PHASE 2 EVALUATION REPORT - ETH/USDC Base Bot
echo  ============================================================
echo.

if exist ".venv\Scripts\activate.bat" (
    call .venv\Scripts\activate.bat
)

if "%1"=="--json" (
    python -m src.reports.phase2_eval --json --save
) else if "%1"=="--save" (
    python -m src.reports.phase2_eval --save
    echo.
    echo  Laporan tersimpan di logs\phase2_report.txt
) else (
    python -m src.reports.phase2_eval %*
)

echo.
if %ERRORLEVEL% NEQ 0 (
    echo [ERROR] Report gagal dijalankan.
    pause
)
