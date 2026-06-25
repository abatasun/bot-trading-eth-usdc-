@echo off
:: ================================================================
:: Setup Bottom Detector Auto-Start via Windows Task Scheduler
:: Run this script AS ADMINISTRATOR once to register the task.
:: After that, bottom detector will auto-start when you log in.
:: ================================================================

echo Setting up Bottom Detector auto-start...
echo.

set "BOT_DIR=%~dp0"
set "PYTHON=%BOT_DIR%.venv\Scripts\python.exe"
set "TASK_NAME=BottomDetectorBot"

:: Delete existing task if any
schtasks /delete /tn "%TASK_NAME%" /f >nul 2>&1

:: Create task that runs at user logon
schtasks /create ^
  /tn "%TASK_NAME%" ^
  /tr "\"%PYTHON%\" -m src.bottom_detector_cli run" ^
  /sc onlogon ^
  /rl highest ^
  /f

if %errorlevel% equ 0 (
    echo.
    echo ============================================
    echo  SUCCESS: Bottom Detector registered!
    echo  Task name: %TASK_NAME%
    echo  Trigger: At user logon
    echo  Command: python -m src.bottom_detector_cli run
    echo ============================================
    echo.
    echo Bottom detector will auto-start next time you log in.
    echo To start it NOW, run: bottom_detector_run.bat
    echo To remove: schtasks /delete /tn "%TASK_NAME%" /f
) else (
    echo.
    echo ERROR: Failed to create task.
    echo Make sure you run this script as Administrator.
)

echo.
pause
