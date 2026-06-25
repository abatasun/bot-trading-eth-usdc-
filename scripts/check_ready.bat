@echo off
cd /d "%~dp0"
.venv\Scripts\python.exe _live_readiness_check.py
pause
