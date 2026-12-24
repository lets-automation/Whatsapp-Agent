$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw 'Install uv first, or use the Python commands in README.md.'
}
uv sync --locked
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
uv run python -m app.cli init
if ($LASTEXITCODE -ne 0) { throw 'Initialization failed.' }
uv run python -m app.cli doctor
if ($LASTEXITCODE -ne 0) { throw 'Resolve the reported configuration issues first.' }
Write-Host 'Open http://127.0.0.1:8000 and unlock with ADMIN_TOKEN from your private .env.'
uv run python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
