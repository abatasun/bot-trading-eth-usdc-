@echo off
title Bottom Detector (Continuous)
cd /d "%~dp0"
echo [Bottom Detector] Starting continuous mode...
echo [Bottom Detector] Evaluates all assets every 4H boundary
echo [Bottom Detector] Writes shared state for grid/swing bots
echo [Bottom Detector] Press Ctrl+C to stop
echo.
.venv\Scripts\python.exe -m src.bottom_detector_cli run
pause
