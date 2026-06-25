@echo off
REM ─────────────────────────────────────────────────────────────────
REM EMERGENCY STOP — kill semua bot trading immediately.
REM
REM Pakai ini kalau:
REM  - Bot trade salah arah berkali-kali
REM  - Detect anomaly serius (slippage tinggi, frequent reverts)
REM  - Wallet di-compromise (suspect)
REM  - Mau adjust setting/code
REM
REM EFFECT:
REM  1. Kill semua python.exe yang running bot/monitor/alert
REM  2. State files TIDAK dihapus (posisi aman, tinggal restart)
REM  3. Window cmd akan close
REM
REM SETELAH STOP:
REM  - Cek state: type logs\swing_state.json
REM  - Cek wallet (kalau live mode): bot saldo on-chain
REM  - Resolve issue dulu sebelum restart
REM  - Restart pakai run_all_bots.bat
REM ─────────────────────────────────────────────────────────────────

setlocal
cd /d "%~dp0"

echo ============================================================
echo  EMERGENCY STOP - All Bot Processes
echo ============================================================
echo.

powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\emergency_stop.ps1"
set EXITCODE=%ERRORLEVEL%

echo.
if "%EXITCODE%"=="0" (
    echo ============================================================
    echo  STATUS: All bots stopped successfully.
    echo ============================================================
    echo.
    echo Cek state files untuk memastikan posisi aman:
    echo   type logs\swing_state.json
    echo   type logs\accumulator_state.json
    echo.
    echo Untuk restart: run_all_bots.bat
) else (
    echo ============================================================
    echo  WARNING: Beberapa process tidak bisa di-kill.
    echo ============================================================
    echo.
    echo Try manual: tutup window cmd di taskbar atau Task Manager.
)

echo.
pause
