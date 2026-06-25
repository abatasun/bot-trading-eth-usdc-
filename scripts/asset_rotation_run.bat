@echo off
title Asset Rotation Bot (Paper)
cd /d "%~dp0"
echo [Asset Rotation] Starting continuous mode...
echo [Asset Rotation] Monitors 11 assets, rotates every 4H UTC boundary
echo [Asset Rotation] Tranche size: 25%% of equity
echo [Asset Rotation] Press Ctrl+C to stop
echo.
.venv\Scripts\python.exe -m src.asset_rotation run
pause
