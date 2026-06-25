@echo off
REM Paper-mode accumulator: jalan terus, tick tiap 1 jam.
REM Tutup dengan Ctrl+C — state otomatis tersimpan.
REM Edit angka di bawah sesuai kebutuhan Anda.

cd /d "%~dp0"
call .venv\Scripts\activate.bat

python -m src.accumulator_paper run ^
    --usdc 6300 ^
    --weekly-usd 200 ^
    --dip-pct 6 --dip-usd 300 ^
    --dd-pct 12 --dd-usd 500 ^
    --poll-seconds 3600

pause
