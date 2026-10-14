# One-time local setup for Windows (PowerShell 7+). Usage: .\scripts\bootstrap.ps1 [-NoRL] [-NoSeed]
param([switch]$NoRL, [switch]$NoSeed)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
  Write-Host "Installing uv..."; powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}
if (-not (Get-Command node -ErrorAction SilentlyContinue)) { throw "Node.js 20+ is required: https://nodejs.org" }
if (-not (Test-Path "$Root\.env")) { Copy-Item "$Root\.env.example" "$Root\.env"; Write-Host "Created .env from .env.example" }

Set-Location "$Root\backend"
uv venv --python 3.12 .venv
$py = "$Root\backend\.venv\Scripts\python.exe"
if (-not $NoRL) {
  uv pip install --python $py --index-strategy unsafe-best-match --extra-index-url https://download.pytorch.org/whl/cpu "torch>=2.5"
  uv pip install --python $py -r pyproject.toml --extra dev --extra providers --extra rl
} else {
  uv pip install --python $py -r pyproject.toml --extra dev --extra providers
}
& "$Root\backend\.venv\Scripts\alembic.exe" upgrade head

Set-Location "$Root\frontend"; npm install --no-audit --no-fund
if (-not $NoSeed) { & $py "$Root\scripts\seed_demo_data.py" }

Write-Host ""
Write-Host "Setup complete. In two terminals:"
Write-Host "  1) cd backend; .\.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000"
Write-Host "  2) cd frontend; npm run dev"
Write-Host "Open http://127.0.0.1:5173 (demo login: demo@finsight.example / DemoPass123!)"
