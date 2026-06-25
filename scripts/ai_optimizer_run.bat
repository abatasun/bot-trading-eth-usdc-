@echo off
title AI Optimizer (Daily)
cd /d "%~dp0"
echo [AI Optimizer] Running evaluation + tuning + anomaly check...
echo.
.venv\Scripts\python.exe -m src.ai_optimizer run-all
pause
