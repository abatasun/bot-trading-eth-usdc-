@echo off
cd /d "%~dp0"
.venv\Scripts\python.exe -m src.bottom_detector_cli run --multi
