@echo off
REM Kirim daily summary ke Telegram. Cocok dijalankan via Task Scheduler 1x/hari.
cd /d "%~dp0"
".venv\Scripts\python.exe" _daily_summary.py
exit /b %errorlevel%
