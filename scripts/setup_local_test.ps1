[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$SuperuserPassword,
    [string]$DbHost = '127.0.0.1'
)

# Готовит локальный PostgreSQL (без Docker) для интеграционных тестов.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { $python = 'python' }

$env:POSTGRES_SUPERUSER_PASSWORD = $SuperuserPassword
$env:PGHOST = $DbHost
& $python scripts\provision_local_test.py
if ($LASTEXITCODE -ne 0) { throw 'не удалось подготовить тестовые БД' }

Write-Host 'Готово. Тесты: .\.venv\Scripts\python.exe -m pytest tests -m "integration or system"'

