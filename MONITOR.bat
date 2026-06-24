@echo off
   cd /d "C:\Users\akunp\.cursor\projects\empty-window\eth-usdc-base-bot"
   set PYTHONPATH=C:\Users\akunp\.cursor\projects\empty-window\eth-usdc-base-bot
   echo ============================================
   echo  MONITORING SUITE - 4 BOT
   echo ============================================
   echo.

   echo [1/4] Starting Alert Daemon (60s polling)...
   start "Alert Daemon" cmd /c ".venv\Scripts\python.exe scripts\_alerts.py --interval 60"
   timeout /t 5 /nobreak >nul

   echo [2/4] Starting Fast Alert Daemon (30s polling)...
   start "Fast Alert" cmd /c ".venv\Scripts\python.exe scripts\alerts_fast.py --interval 30"
   timeout /t 5 /nobreak >nul

   echo [3/4] Starting Top Detector (4H cycle)...
   start "Top Detector" cmd /c ".venv\Scripts\python.exe -m src.top_detector_cli run"
   timeout /t 5 /nobreak >nul

   echo [4/4] Starting Bottom Detector (4H cycle)...
   start "Bottom Detector" cmd /c ".venv\Scripts\python.exe -m src.bottom_detector_cli run"

   echo.
   echo ============================================
   echo  All 4 monitoring bots started!
   echo  Check taskbar for minimized windows.
   echo ============================================
   echo.
   echo To stop all: Close each window or run:
   echo taskkill /F /IM python.exe
   echo.
   pause