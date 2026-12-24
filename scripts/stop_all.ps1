# Stops this project's agent and tunnel only. Exit code 1: another program owns the port.
param([int]$Port = 8000, [switch]$SkipPortCheck)
$root = Split-Path -Parent $PSScriptRoot
$tunnel = Join-Path $root 'data\tools\cloudflared.exe'

Get-CimInstance Win32_Process -Filter "Name='cloudflared.exe'" |
    Where-Object { $_.ExecutablePath -eq $tunnel } |
    ForEach-Object { Write-Host "Stopping tunnel ($($_.ProcessId))"; Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

# The virtual environment's Python may appear as a parent and child: match both by project path.
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -match 'uvicorn\s+app\.main:app' -and $_.CommandLine -match "--port\s+$Port\b" -and
        ($_.CommandLine.Contains($root) -or "$($_.ExecutablePath)".StartsWith($root + '\')) } |
    ForEach-Object { Write-Host "Stopping agent ($($_.ProcessId))"; Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

if ($SkipPortCheck) { exit 0 }  # deploy.bat: Docker itself may hold the port

for ($i = 0; $i -lt 10; $i++) {
    $busy = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $busy) { exit 0 }
    Start-Sleep -Milliseconds 500
}
Write-Host "Port $Port is used by another program (process $($busy.OwningProcess)). Close it, then try again."
exit 1
