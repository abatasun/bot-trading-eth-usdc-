@echo off
REM Bot monitoring dashboard — read-only, aman dipanggil kapan saja.
REM Usage:
REM   monitor.bat          - cetak status saat ini
REM   monitor.bat 24h      - tail 24 jam terakhir
REM   monitor.bat 7d       - tail 7 hari
REM   monitor.bat json     - output JSON

cd /d "%~dp0"

if "%~1"=="json" (
    .venv\Scripts\python.exe -m scripts.monitor --json
) else if "%~1"=="" (
    .venv\Scripts\python.exe -m scripts.monitor
    pause
) else (
    .venv\Scripts\python.exe -m scripts.monitor --tail %~1
    pause
)
