# Selalu pakai Python dari .venv (tidak perlu Activate.ps1)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Host "Belum ada .venv — jalankan: python -m venv .venv && .\.venv\Scripts\pip install -r requirements.txt" -ForegroundColor Red
    exit 1
}
& $py -u -m src.main --no-ws @args
