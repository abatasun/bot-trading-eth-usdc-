# RSI Divergence Bot — Auto-restart wrapper
# Jalankan: powershell -ExecutionPolicy Bypass -File run_rsi_div_bot.ps1

$ErrorActionPreference = "Continue"
$projectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $projectDir

Write-Host "=== RSI Divergence Bot (Auto-Restart) ===" -ForegroundColor Cyan
Write-Host "Press Ctrl+C to stop permanently."
Write-Host ""

while ($true) {
    Write-Host "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] Starting bot..." -ForegroundColor Green
    & .\.venv\Scripts\python.exe -m src.rsi_divergence_cli paper run
    $exitCode = $LASTEXITCODE
    Write-Host "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] Bot exited (code: $exitCode). Restarting in 10s..." -ForegroundColor Yellow
    Start-Sleep -Seconds 10
}
