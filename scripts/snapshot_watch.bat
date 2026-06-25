@echo off
REM Loop snapshot tiap 60 detik. Tutup window atau Ctrl+C untuk berhenti.
REM Edit angka di --watch untuk ubah interval (detik).
title Swing Trigger Watch
cd /d "%~dp0"
".venv\Scripts\python.exe" _snapshot_triggers.py --watch 60
pause
