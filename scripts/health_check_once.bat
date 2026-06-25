@echo off
REM Sekali jalan, exit setelah cek. Cocok untuk Task Scheduler.
cd /d "%~dp0"
".venv\Scripts\python.exe" _health_check.py
