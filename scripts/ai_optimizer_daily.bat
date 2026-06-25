@echo off
cd /d "%~dp0"
.venv\Scripts\python.exe -m src.ai_optimizer run-all > logs\ai_optimizer\daily_task.log 2>&1
