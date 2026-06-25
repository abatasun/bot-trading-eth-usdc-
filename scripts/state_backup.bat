@echo off
REM Backup state files harian. Cocok via Task Scheduler 1x/hari.
cd /d "%~dp0"
".venv\Scripts\python.exe" _state_backup.py --keep 30
