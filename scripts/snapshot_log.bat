@echo off
REM Loop snapshot tiap 5 menit dan append ke logs\triggers_snapshot.csv.
REM Cocok dijalankan terus untuk dataset historis.
title Swing Trigger Logger
cd /d "%~dp0"
".venv\Scripts\python.exe" _snapshot_triggers.py --watch 300 --csv
pause
