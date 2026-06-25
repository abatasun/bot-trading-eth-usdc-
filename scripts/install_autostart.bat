@echo off
REM ================================================================
REM Install auto-start: bot otomatis jalan saat PC nyala.
REM
REM Membuat shortcut START_BOT.bat di Windows Startup folder.
REM Jalankan sekali saja. Untuk uninstall: jalankan uninstall_autostart.bat
REM ================================================================

setlocal
cd /d "%~dp0"

set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "SHORTCUT=%STARTUP%\ETH-Bot-AutoStart.bat"

echo @echo off > "%SHORTCUT%"
echo cd /d "%~dp0" >> "%SHORTCUT%"
echo start "" /min cmd /c "START_BOT.bat" >> "%SHORTCUT%"

echo.
echo  ============================================
echo   Auto-start installed!
echo  ============================================
echo.
echo  Location: %SHORTCUT%
echo.
echo  Bot akan otomatis start saat Windows login.
echo  Untuk hapus: jalankan uninstall_autostart.bat
echo.
pause
