@echo off
:: ================================================================
:: Setup Daily Summary Auto-Schedule via Windows Task Scheduler
:: Run this script AS ADMINISTRATOR once to register the task.
:: After that, daily summary will be sent to Telegram every day at 08:00.
:: ================================================================

echo Setting up Daily Summary auto-schedule (08:00 every day)...
echo.

set "BOT_DIR=%~dp0"
set "PYTHON=%BOT_DIR%.venv\Scripts\python.exe"
set "SCRIPT=%BOT_DIR%_daily_summary.py"
set "TASK_NAME=DailySummaryBot"

:: Delete existing task if any
schtasks /delete /tn "%TASK_NAME%" /f >nul 2>&1

:: Create task that runs daily at 08:00
:: Use /d (start-in directory) via XML or use a wrapper bat
schtasks /create ^
  /tn "%TASK_NAME%" ^
  /tr "\"%BOT_DIR%daily_summary.bat\"" ^
  /sc daily ^
  /st 08:00 ^
  /rl highest ^
  /f

if %errorlevel% equ 0 (
    echo.
    echo ============================================
    echo  SUCCESS: Daily Summary registered!
    echo  Task name: %TASK_NAME%
    echo  Trigger: Every day at 08:00
    echo  Command: daily_summary.bat
    echo  Working dir: %BOT_DIR%
    echo ============================================
    echo.
    echo Daily summary will be sent to Telegram every morning at 08:00.
    echo To test NOW, run: daily_summary.bat
    echo To remove: schtasks /delete /tn "%TASK_NAME%" /f
) else (
    echo.
    echo ERROR: Failed to create task.
    echo Make sure you run this script as Administrator.
)

echo.
pause
