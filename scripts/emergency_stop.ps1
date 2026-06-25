# Emergency stop — kill semua bot trading.
# Dipanggil dari emergency_stop.bat untuk reliability (multi-line PS susah inline di .bat).

$pyPattern = 'accumulator_paper|accumulator_swing_cli|_alerts\.py|_snapshot_triggers\.py|_monitor_daemon\.py'
$cmdPattern = 'run_swing_bot|run_dca_bot|alerts\.bat|snapshot_log\.bat|monitor_daemon\.bat'

$procs = Get-CimInstance Win32_Process | Where-Object {
    ($_.Name -eq 'python.exe' -and $_.CommandLine -match $pyPattern) -or
    ($_.Name -eq 'cmd.exe' -and $_.CommandLine -match $cmdPattern)
}

if (-not $procs) {
    Write-Host "No bot processes running."
    exit 0
}

Write-Host "Killing $($procs.Count) processes..."
foreach ($p in $procs) {
    Write-Host "  PID $($p.ProcessId) ($($p.Name))"
    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
}

Start-Sleep -Seconds 2

$remaining = Get-CimInstance Win32_Process | Where-Object {
    ($_.Name -eq 'python.exe' -and $_.CommandLine -match $pyPattern) -or
    ($_.Name -eq 'cmd.exe' -and $_.CommandLine -match $cmdPattern)
}

if ($remaining) {
    Write-Host "WARN: $($remaining.Count) still running"
    exit 1
}

Write-Host "All bot processes stopped cleanly."
exit 0
