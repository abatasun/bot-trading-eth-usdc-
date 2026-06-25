$dir = Get-Location
$i = 0
while ($true) {
    $ts = Get-Date -Format "HH:mm:ss"
    try {
        $output = python -m src.ml_scalper_cli tick paper 2>&1 | Out-String
        $action = if ($output -match 'Action: (\w+)') { $Matches[1] } else { 'unknown' }
        $reason = if ($output -match 'Reason: (.+)') { $Matches[1].Substring(0, [Math]::Min(60, $Matches[1].Length)) } else { '' }
        Write-Host "[$ts] Tick $i : action=$action reason=$reason"
        $i++
    } catch {
        Write-Host "[$ts] Tick error: $_"
    }
    Start-Sleep -Seconds 300
}
