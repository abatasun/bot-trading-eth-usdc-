@echo off
title VENV Health Check
cd /d "%~dp0"

setlocal enabledelayedexpansion

set FAILED=0

echo ========================================
echo Virtual Environment Health Check
echo ========================================
echo.

:: Check .venv\Scripts\python.exe
echo Checking Python executable...
if not exist ".venv\Scripts\python.exe" (
    echo [FAIL] .venv\Scripts\python.exe not found
    echo [FAIL] Please recreate the virtual environment:
    echo        python -m venv .venv
    pause
    exit /b 1
)
echo [OK] Python executable found
echo.

:: Check .venv\Scripts\pip.exe
echo Checking pip executable...
if not exist ".venv\Scripts\pip.exe" (
    echo [FAIL] .venv\Scripts\pip.exe not found
    echo [FAIL] Please recreate the virtual environment:
    echo        python -m venv .venv
    pause
    exit /b 1
)
echo [OK] pip executable found
echo.

:: Create logs directory if it doesn't exist
if not exist "logs" (
    echo Creating logs directory...
    mkdir logs
    echo [INFO] logs directory created
    echo.
)

:: Check critical package imports
echo ========================================
echo Checking Critical Packages
echo ========================================
echo.

set PACKAGES=numpy pandas lightgbm sklearn aiohttp pydantic pydantic_settings web3 fastapi dotenv rich pytest matplotlib websockets eth_account

for %%P in (%PACKAGES%) do (
    .venv\Scripts\python.exe -c "import %%P" 2>nul
    if errorlevel 1 (
        echo [FAIL] %%P
        set FAILED=1
    ) else (
        echo [OK]   %%P
    )
)
echo.

:: Check file existence
echo ========================================
echo Checking Critical Files
echo ========================================
echo.

if exist "logs\ml_scalper_model.pkl" (
    echo [OK]   logs\ml_scalper_model.pkl
) else (
    echo [WARN] logs\ml_scalper_model.pkl not found
)

if exist "logs\ml_scalper_model.pkl.bak" (
    echo [OK]   logs\ml_scalper_model.pkl.bak
) else (
    echo [INFO] logs\ml_scalper_model.pkl.bak not found
)

if exist "src\ml_scalper\model.py" (
    echo [OK]   src\ml_scalper\model.py
) else (
    echo [WARN] src\ml_scalper\model.py not found
)

echo.
echo ========================================

:: Show fix command if any package failed
if %FAILED%==1 (
    echo.
    echo [INFO] Run the following to fix missing packages:
    echo.
    echo        .venv\Scripts\pip.exe install numpy pandas lightgbm scikit-learn aiohttp pydantic pydantic-settings web3 fastapi python-dotenv rich pytest matplotlib websockets eth-account
    echo.
)

echo Health check complete.
pause