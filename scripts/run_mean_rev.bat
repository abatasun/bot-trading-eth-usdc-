@echo off
cd /d %~dp0
call .venv\Scripts\activate.bat
python -m src.mean_reversion_cli run
pause
