@echo off
REM Cek status accumulator paper mode tanpa mengubah apa pun.

cd /d "%~dp0"
call .venv\Scripts\activate.bat
python -m src.accumulator_paper status
pause
