@echo off
REM Cetak snapshot indikator + jarak ke trigger satu kali ke layar.
cd /d "%~dp0"
".venv\Scripts\python.exe" _snapshot_triggers.py
echo.
pause
