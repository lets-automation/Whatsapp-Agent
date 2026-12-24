$ErrorActionPreference = 'Stop'
$taskRoot = $PSScriptRoot
$taskExe = Join-Path $taskRoot 'data\tools\cloudflared.exe'
$taskLog = Join-Path $taskRoot 'data\tunnel.manual.log'
$taskUrlFile = Join-Path $taskRoot 'data\tunnel-url.txt'

if (-not (Test-Path -LiteralPath $taskExe)) {
    throw 'The Cloudflare tunnel client is missing from data\tools\cloudflared.exe.'
}
$taskExpectedHash = '2837888cc0f5d58f15b6dc478376de90b4d3ba5241c7947455d1e0a0df429712'
if ((Get-FileHash -LiteralPath $taskExe -Algorithm SHA256).Hash.ToLowerInvariant() -ne $taskExpectedHash) {
    throw 'The tunnel client checksum differs from the verified 2026.9.1 release.'
}
try {
    $taskHealth = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/healthz' -TimeoutSec 5
    if ($taskHealth.status -ne 'ok') { throw 'The agent is not healthy.' }
} catch {
    throw 'Start the local agent first: run .\Start-Demo.ps1 in another terminal.'
}

Set-Content -LiteralPath $taskLog -Value ''
Set-Content -LiteralPath $taskUrlFile -Value ''
Write-Host 'Starting the free tunnel to the agent on this computer.'
Write-Host 'Keep this terminal open. Press Ctrl+C to stop the tunnel.'
Write-Host 'Once a trycloudflare.com URL appears, tell Codex: tunnel started.'

# Run visibly in the user's terminal. URL capture lets setup continue without
# asking the user to copy logs or secrets into chat.
$ErrorActionPreference = 'Continue'
& $taskExe tunnel --no-autoupdate --protocol http2 --url http://127.0.0.1:8000 2>&1 | ForEach-Object {
    $taskLine = $_.ToString()
    Add-Content -LiteralPath $taskLog -Value $taskLine
    if ($taskLine -match 'https://[a-z0-9.-]+\.trycloudflare\.com') {
        Set-Content -LiteralPath $taskUrlFile -Value $Matches[0]
    }
    Write-Host $taskLine
}
