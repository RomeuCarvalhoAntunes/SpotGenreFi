param([switch]$Local)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if ($Local) {
    $pythonCommand = Get-Command python3 -ErrorAction SilentlyContinue
    if (-not $pythonCommand) { $pythonCommand = Get-Command python -ErrorAction Stop }
    & $pythonCommand.Source -m venv .venv
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    $localPython = if (Test-Path '.venv/Scripts/python.exe') { '.venv/Scripts/python.exe' } else { '.venv/bin/python' }
    & $localPython -m pip install --disable-pip-version-check -r requirements.txt
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    & $localPython -m app --background
} else {
    docker compose up --build -d app
}
exit $LASTEXITCODE
