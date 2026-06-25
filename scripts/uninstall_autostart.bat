@echo off
REM ─────────────────────────────────────────────────────────────────
REM Uninstall auto-start: hapus shortcut dari folder Startup Windows.
REM File run_swing_bot.bat tetap ada (tidak ikut dihapus).
REM ─────────────────────────────────────────────────────────────────

setlocal

set STARTUP_DIR=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup
set SHORTCUT=%STARTUP_DIR%\SwingAccumulatorBot.lnk

echo ============================================================
echo  UNINSTALL AUTO-START
echo ============================================================
echo  Target  : %SHORTCUT%
echo ============================================================

if not exist "%SHORTCUT%" (
    echo.
    echo Shortcut tidak ditemukan. Auto-start memang tidak terpasang.
    pause
    exit /b 0
)

set /p CONFIRM=Yakin hapus auto-start? (Y/N): 
if /I not "%CONFIRM%"=="Y" (
    echo Dibatalkan.
    exit /b 0
)

del "%SHORTCUT%"
if errorlevel 1 (
    echo [ERROR] Gagal hapus shortcut.
    pause
    exit /b 1
)

echo.
echo ✓ Auto-start dihapus. Bot tidak akan jalan otomatis lagi.
echo.
echo Catatan: bot yang SEDANG jalan tidak terpengaruh.
echo Untuk stop bot aktif: tutup window-nya atau Ctrl+C.
echo.
pause
