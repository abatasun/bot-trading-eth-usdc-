@echo off
:: Install Bottom Detector services as Windows Task Scheduler tasks
:: Run this file as Administrator once to set up auto-start on login

set "PROJECT_DIR=%~dp0"

echo ============================================================
echo  Installing Bottom Detector Auto-Start Tasks
echo ============================================================
echo.

:: Delete existing tasks if they exist (ignore errors)
schtasks /Delete /TN "BottomDetectorMulti" /F >nul 2>&1
schtasks /Delete /TN "BottomDetectorMacro" /F >nul 2>&1

:: Create task: Multi-Asset Swing Bottom Detector (runs on login)
schtasks /Create /TN "BottomDetectorMulti" /TR "\"%PROJECT_DIR%bottom_detector_multi.bat\"" /SC ONLOGON /RL HIGHEST /F
if %ERRORLEVEL% EQU 0 (
    echo [OK] BottomDetectorMulti - akan jalan otomatis saat login
) else (
    echo [GAGAL] BottomDetectorMulti - jalankan script ini sebagai Administrator
)

echo.

:: Create task: Macro Bottom Detector (runs on login)
schtasks /Create /TN "BottomDetectorMacro" /TR "\"%PROJECT_DIR%bottom_detector_macro.bat\"" /SC ONLOGON /RL HIGHEST /F
if %ERRORLEVEL% EQU 0 (
    echo [OK] BottomDetectorMacro - akan jalan otomatis saat login
) else (
    echo [GAGAL] BottomDetectorMacro - jalankan script ini sebagai Administrator
)

echo.
echo ============================================================
echo  Selesai! Kedua detector akan auto-start setiap login.
echo  Untuk start sekarang tanpa restart:
echo    bottom_detector_multi.bat
echo    bottom_detector_macro.bat
echo ============================================================
pause
