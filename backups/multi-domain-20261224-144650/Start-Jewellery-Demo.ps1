<#
  Starts the WhatsApp agent with the diamond-jewellery demo pack.
  .env is NOT modified: these process-level variables override it for this run only.

  .\Start-Jewellery-Demo.ps1            # live: Meta test number + AI from .env (LLM_PROVIDER)
  .\Start-Jewellery-Demo.ps1 -Offline   # rehearsal: browser simulator + offline scripted AI, no API calls
#>
param(
    [switch]$Offline,
    [int]$Port = 8000
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw 'Install uv first (https://docs.astral.sh/uv/).' }
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
    throw "Port $Port is already in use. Stop the other server (or .\Stop-Demo.ps1) or pass -Port 8001."
}

$env:KNOWLEDGE_DIR = './knowledge-jewellery'
$env:SYSTEM_PROMPT_PATH = './prompts/jewellery-system.txt'
if ($Offline) {
    $env:WHATSAPP_MODE = 'simulator'
    $env:LLM_PROVIDER = 'mock'
    $env:DATABASE_PATH = './data/jewellery-rehearsal.sqlite3'
    Write-Host 'OFFLINE rehearsal: simulator + scripted assistant. No WhatsApp or AI calls are made.'
} else {
    $env:DATABASE_PATH = './data/jewellery-demo.sqlite3'
    Write-Host 'LIVE mode: WhatsApp + AI settings come from .env.'
}

uv sync --locked
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
uv run python -m app.cli doctor
if ($LASTEXITCODE -ne 0) { throw 'Fix the issues listed above (in .env), then run this again.' }
Write-Host "Console: http://127.0.0.1:$Port  (unlock with ADMIN_TOKEN from your private .env)"
uv run python -m uvicorn app.main:app --host 127.0.0.1 --port $Port --no-access-log
