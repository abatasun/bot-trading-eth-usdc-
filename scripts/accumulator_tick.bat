@echo off
REM Eksekusi 1 tick sekali lalu keluar.
REM Cocok untuk dipakai oleh Windows Task Scheduler tiap 1 jam.

cd /d "%~dp0"
call .venv\Scripts\activate.bat

python -m src.accumulator_paper tick ^
    --usdc 6300 ^
    --weekly-usd 200 ^
    --dip-pct 6 --dip-usd 300 ^
    --dd-pct 12 --dd-usd 500
