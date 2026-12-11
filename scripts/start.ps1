[CmdletBinding()]
param([switch]$SkipBootstrap)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

# Windows PowerShell 5.1 превращает stderr docker в ошибки и при EAP=Stop прерывает скрипт
# после успешной команды. Внешние команды проверяются по $LASTEXITCODE.
$previous = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
try {
    docker compose up -d postgres
    if ($LASTEXITCODE -ne 0) { throw 'не удалось поднять postgres' }

    $healthy = $false
    for ($attempt = 0; $attempt -lt 60; $attempt++) {
        $id = @(docker compose ps -q postgres | Where-Object { "$_" -match '^[0-9a-f]{12,64}$' })
        if ($id.Count -gt 0) {
            $state = docker inspect --format '{{.State.Health.Status}}' $id[0]
            if ($state -eq 'healthy') { $healthy = $true; break }
        }
        Start-Sleep -Seconds 2
    }
    if (-not $healthy) { throw 'postgres не перешёл в состояние healthy' }

    docker compose --profile tools run --rm provision
    if ($LASTEXITCODE -ne 0) { throw 'provision завершился ошибкой' }

    docker compose --profile tools run --rm migrate
    if ($LASTEXITCODE -ne 0) { throw 'migrate завершился ошибкой' }

    if (-not $SkipBootstrap) {
        docker compose --profile tools run --rm cli bootstrap
        if ($LASTEXITCODE -ne 0) { throw 'bootstrap завершился ошибкой' }
    }

    docker compose up -d filter registry worker
    if ($LASTEXITCODE -ne 0) { throw 'не удалось запустить приложения' }

    Start-Sleep -Seconds 5
    docker compose ps
} finally {
    $ErrorActionPreference = $previous
}
Write-Host 'Интерфейс: https://localhost:8443'
