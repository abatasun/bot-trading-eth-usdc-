@echo off
title Top Detector (Continuous)
cd /d "%~dp0"
echo [Top Detector] Starting continuous mode...
echo [Top Detector] Evaluates all assets every 4H boundary
echo [Top Detector] Writes shared state for grid/swing bots
echo [Top Detector] Press Ctrl+C to stop
echo.
.venv\Scripts\python.exe -m src.top_detector_cli run
pause
