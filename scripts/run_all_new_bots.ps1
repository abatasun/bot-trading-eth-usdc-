# Start ALL new bots with auto-restart in separate windows
# Jalankan: powershell -ExecutionPolicy Bypass -File run_all_new_bots.ps1

$projectDir = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Host "Starting all new bots..." -ForegroundColor Cyan

# RSI Divergence Bot
Start-Process powershell -ArgumentList "-ExecutionPolicy Bypass -NoExit -File `"$projectDir\run_rsi_div_bot.ps1`"" -WorkingDirectory $projectDir
Write-Host "  [OK] RSI Divergence Bot" -ForegroundColor Green

# Mean Reversion Bot
Start-Process powershell -ArgumentList "-ExecutionPolicy Bypass -NoExit -File `"$projectDir\run_mean_rev_bot.ps1`"" -WorkingDirectory $projectDir
Write-Host "  [OK] Mean Reversion Bot" -ForegroundColor Green

Write-Host ""
Write-Host "Both bots started in separate windows with auto-restart." -ForegroundColor Cyan
Write-Host "Close the windows to stop them." -ForegroundColor Yellow
