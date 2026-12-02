$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $Root 'backend')
try {
    if (-not (Test-Path '.venv/Scripts/python.exe') -or -not (Test-Path '../frontend/dist/index.html')) {
        throw 'Run scripts/install.ps1 first.'
    }
    & '.venv/Scripts/python.exe' -m app
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
