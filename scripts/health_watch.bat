@echo off
title Health Watchdog
cd /d "%~dp0"
".venv\Scripts\python.exe" _health_check.py --watch 600
pause
