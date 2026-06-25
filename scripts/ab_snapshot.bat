@echo off
REM Append A/B snapshot harian. Cocok via Task Scheduler.
cd /d "%~dp0"
".venv\Scripts\python.exe" _ab_snapshot.py
