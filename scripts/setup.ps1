[CmdletBinding()]
param([switch]$Force)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function New-Secret([int]$bytes = 24) {
    $buffer = New-Object byte[] $bytes
    $generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $generator.GetBytes($buffer)
    $generator.Dispose()
    return ([Convert]::ToBase64String($buffer) -replace '[^A-Za-z0-9]', 'A')
}

if ((Test-Path '.env') -and -not $Force) {
    Write-Host '.env уже существует, пароли не меняются (используйте -Force для перевыпуска).'
} else {
    $template = Get-Content '.env.example' -Raw
    $names = @(
        'POSTGRES_PASSWORD', 'MIGRATION_OWNER_PASSWORD', 'FILTER_API_PASSWORD',
        'FILTER_WORKER_PASSWORD', 'FILTER_OPERATOR_PASSWORD', 'REGISTRY_SERVICE_PASSWORD',
        'BOOTSTRAP_ADMIN_PASSWORD', 'BOOTSTRAP_AUDITOR_PASSWORD',
        'BOOTSTRAP_SPECIALIST_PASSWORD', 'BOOTSTRAP_EMPLOYEE_PASSWORD'
    )
    foreach ($name in $names) {
        $value = New-Secret
        $template = [regex]::Replace($template, "(?m)^$name=.*$", "$name=$value")
    }
    Set-Content -Path '.env' -Value $template -Encoding UTF8 -NoNewline
    Write-Host '.env создан со случайными паролями (файл в .gitignore).'
}

$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { $python = 'python' }

# Windows PowerShell 5.1 превращает stderr внешних программ (прогресс docker) в ошибки и при
# EAP=Stop прерывает скрипт даже после успешной команды. Поэтому EAP временно ослабляется,
# а результат проверяется по $LASTEXITCODE.
$certs = 0
$build = 0
$previous = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
try {
    $certsArgs = @('scripts\make_certs.py')
    if ($Force) { $certsArgs += '--force' }
    & $python @certsArgs
    $certs = $LASTEXITCODE
    if ($certs -eq 0) {
        docker compose build
        $build = $LASTEXITCODE
    }
} finally {
    $ErrorActionPreference = $previous
}
if ($certs -ne 0) { throw 'не удалось выпустить сертификаты' }
if ($build -ne 0) { throw 'docker compose build завершился ошибкой' }
Write-Host 'Окружение готово. Запуск: scripts\start.ps1'
