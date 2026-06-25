@echo off
REM ─────────────────────────────────────────────────────────────────
REM Trading Dashboard: start backend (FastAPI) + frontend (Vite React)
REM
REM Backend : http://localhost:8000  (API + WebSocket)
REM Frontend: http://localhost:3000  (UI)
REM
REM Tutup window ini atau tekan Ctrl+C untuk stop kedua proses.
REM ─────────────────────────────────────────────────────────────────

setlocal EnableDelayedExpansion
cd /d "%~dp0"

echo ============================================================
echo  Trading Dashboard — Startup
echo ============================================================
echo.

REM ─────────────────────────────────────────────────────────────────
REM 1. Check Python available
REM ─────────────────────────────────────────────────────────────────
echo [1/4] Checking Python...

where python >nul 2>&1
if %ERRORLEVEL% neq 0 (
    echo.
    echo ERROR: Python tidak ditemukan di PATH.
    echo.
    echo Install Python 3.10+ dari https://www.python.org/downloads/
    echo Pastikan centang "Add Python to PATH" saat instalasi.
    echo.
    goto :fail
)

REM Activate venv if available
if exist ".venv\Scripts\activate.bat" (
    call .venv\Scripts\activate.bat
    echo        Python venv activated.
) else (
    echo        WARNING: .venv tidak ditemukan, menggunakan system Python.
)

echo        Python OK.
echo.

REM ─────────────────────────────────────────────────────────────────
REM 2. Check Python dependencies
REM ─────────────────────────────────────────────────────────────────
echo [2/4] Checking Python dependencies...

set "MISSING_PKGS="

python -c "import fastapi" >nul 2>&1
if %ERRORLEVEL% neq 0 set "MISSING_PKGS=!MISSING_PKGS! fastapi"

python -c "import uvicorn" >nul 2>&1
if %ERRORLEVEL% neq 0 set "MISSING_PKGS=!MISSING_PKGS! uvicorn"

python -c "import pydantic_settings" >nul 2>&1
if %ERRORLEVEL% neq 0 set "MISSING_PKGS=!MISSING_PKGS! pydantic-settings"

python -c "import websockets" >nul 2>&1
if %ERRORLEVEL% neq 0 set "MISSING_PKGS=!MISSING_PKGS! websockets"

python -c "import httpx" >nul 2>&1
if %ERRORLEVEL% neq 0 set "MISSING_PKGS=!MISSING_PKGS! httpx"

if not "!MISSING_PKGS!"=="" (
    echo.
    echo ERROR: Python packages berikut belum terinstall:
    echo        !MISSING_PKGS!
    echo.
    echo Jalankan command berikut untuk install:
    echo.
    echo   pip install!MISSING_PKGS!
    echo.
    echo Atau jika menggunakan venv:
    echo.
    echo   .venv\Scripts\pip install!MISSING_PKGS!
    echo.
    goto :fail
)

echo        All Python dependencies OK.
echo.

REM ─────────────────────────────────────────────────────────────────
REM 3. Check Node.js available
REM ─────────────────────────────────────────────────────────────────
echo [3/4] Checking Node.js...

where node >nul 2>&1
if %ERRORLEVEL% neq 0 (
    echo.
    echo ERROR: Node.js tidak ditemukan di PATH.
    echo.
    echo Install Node.js 18+ dari https://nodejs.org/
    echo.
    goto :fail
)

echo        Node.js OK.
echo.

REM ─────────────────────────────────────────────────────────────────
REM 4. Check frontend node_modules
REM ─────────────────────────────────────────────────────────────────
echo [4/4] Checking frontend dependencies...

if not exist "src\dashboard\frontend\node_modules" (
    echo.
    echo ERROR: Frontend dependencies belum terinstall.
    echo        Folder src\dashboard\frontend\node_modules tidak ditemukan.
    echo.
    echo Jalankan command berikut untuk install:
    echo.
    echo   cd src\dashboard\frontend
    echo   npm install
    echo.
    goto :fail
)

echo        Frontend node_modules OK.
echo.

REM ─────────────────────────────────────────────────────────────────
REM All checks passed — start services
REM ─────────────────────────────────────────────────────────────────
echo ============================================================
echo  All dependencies OK. Starting dashboard...
echo ============================================================
echo.
echo  Backend  : http://localhost:8000  (API docs: /docs)
echo  Frontend : http://localhost:3000
echo.
echo  Tekan Ctrl+C atau tutup window untuk stop.
echo ============================================================
echo.

REM Start backend in a new window
start "Dashboard Backend" cmd /k "cd /d "%~dp0" && call .venv\Scripts\activate.bat 2>nul && python -m src.dashboard.backend.main"

REM Small delay to let backend start first
timeout /t 2 /nobreak >nul

REM Start frontend in a new window
start "Dashboard Frontend" cmd /k "cd /d "%~dp0%src\dashboard\frontend" && npm run dev"

echo.
echo  Dashboard started in separate windows.
echo  - "Dashboard Backend"  window = FastAPI server
echo  - "Dashboard Frontend" window = Vite dev server
echo.
echo  Tutup kedua window tersebut untuk stop dashboard.
echo.

pause
exit /b 0

:fail
echo.
echo ============================================================
echo  Dashboard gagal start. Perbaiki error di atas lalu coba lagi.
echo ============================================================
echo.
pause
exit /b 1
