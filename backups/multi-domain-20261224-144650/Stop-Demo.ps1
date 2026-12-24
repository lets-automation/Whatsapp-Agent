$ErrorActionPreference = 'Stop'
$taskRoot = $PSScriptRoot
$taskPidFile = Join-Path $taskRoot 'data\server.pid'
if (-not (Test-Path -LiteralPath $taskPidFile)) {
    Write-Host 'No background demo process is recorded. Use Ctrl+C if you started it in a terminal.'
    exit 0
}
$taskServerId = [int](Get-Content -LiteralPath $taskPidFile)
$taskCandidates = @(Get-CimInstance Win32_Process -Filter "ProcessId = $taskServerId OR ParentProcessId = $taskServerId")
$taskOwned = @($taskCandidates | Where-Object {
    $_.CommandLine -and $_.CommandLine.Contains($taskRoot) -and $_.CommandLine -match 'uvicorn\s+app\.main:app'
})
if ($taskOwned.Count -eq 0) {
    Write-Host 'The recorded background server is no longer running. No process was stopped.'
    exit 0
}
# Windows venv Python may launch a child interpreter; stop the verified app child first.
foreach ($taskProcess in ($taskOwned | Where-Object { $_.ParentProcessId -eq $taskServerId })) {
    Stop-Process -Id $taskProcess.ProcessId -ErrorAction SilentlyContinue
}
foreach ($taskProcess in ($taskOwned | Where-Object { $_.ProcessId -eq $taskServerId })) {
    Stop-Process -Id $taskProcess.ProcessId -ErrorAction SilentlyContinue
}
Remove-Item -LiteralPath $taskPidFile
Write-Host 'Stopped this project''s background demo server. Conversation records are preserved.'
