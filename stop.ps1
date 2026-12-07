param([switch]$Local)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if ($Local) {
    $localPython = if (Test-Path '.venv/Scripts/python.exe') { '.venv/Scripts/python.exe' } else { '.venv/bin/python' }
    & $localPython -m app --stop
} else {
    docker compose stop
}
exit $LASTEXITCODE
