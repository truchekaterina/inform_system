[CmdletBinding()]
param([switch]$RemoveData)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

# Windows PowerShell 5.1 превращает stderr docker в ошибки и при EAP=Stop прерывает скрипт
# после успешной команды. Внешние команды проверяются по $LASTEXITCODE.
$previous = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
try {
    if ($RemoveData) {
        Write-Host 'Внимание: том с данными будет удалён.'
        docker compose down -v
    } else {
        docker compose down
    }
    $code = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $previous
}
if ($code -ne 0) { throw "docker compose down завершился ошибкой ($code)" }
Write-Host 'Контур остановлен.'
