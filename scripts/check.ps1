[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { $python = 'python' }

docker compose ps
$ca = Join-Path $root 'deploy\certs\ca.pem'
& $python scripts\healthcheck.py 'https://localhost:8443/readyz' $ca
$filter = $LASTEXITCODE
& $python scripts\healthcheck.py 'https://localhost:8443/healthz' $ca
$liveness = $LASTEXITCODE
if ($filter -ne 0 -or $liveness -ne 0) {
    Write-Host 'Проверка не пройдена.'
    exit 1
}
Write-Host 'Filter готов.'
