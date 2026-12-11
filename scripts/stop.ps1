[CmdletBinding()]
param([switch]$RemoveData)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if ($RemoveData) {
    Write-Host 'Внимание: том с данными будет удалён.'
    docker compose down -v
} else {
    docker compose down
}
