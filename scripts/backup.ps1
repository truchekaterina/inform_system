<#
.SYNOPSIS
    Резервное копирование обеих баз ИС «Вывод → Реестр».

.DESCRIPTION
    Filter и Worker приостанавливаются (контейнеры и данные сохраняются), затем внутри
    контейнера postgres выполняется pg_dump -Fc. Пароль передаётся через stdin в файл
    PGPASSFILE и не попадает в командную строку и журнал. Результат: папка
    backups/<дата>/ с файлами filter.dump, registry.dump и backup_manifest.json.
#>
[CmdletBinding()]
param(
    [string]$BackupRoot = 'backups'
)

$ErrorActionPreference = 'Continue'
# Windows PowerShell 5.1 превращает stderr docker (прогресс stop/exec) в ошибки и при
# EAP=Stop прерывает скрипт после успешной команды. Внешние команды проверяются по
# $LASTEXITCODE; все отказы оформлены явными throw.
. (Join-Path $PSScriptRoot '_backup_common.ps1')
Set-Location $script:Root

$paused = @()

function Invoke-Compose([string[]]$Arguments) {
    & docker compose @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw ("docker compose {0} завершился с кодом {1}" -f ($Arguments -join ' '), $LASTEXITCODE)
    }
}

$envValues = Read-EnvFile (Join-Path $script:Root '.env')
$postgresPassword = Get-PostgresPassword (Join-Path $script:Root '.env')
$stamp = (Get-Date).ToUniversalTime().ToString('yyyy-MM-dd_HHmmss')
$target = Join-Path (Join-Path $script:Root $BackupRoot) $stamp
New-Item -ItemType Directory -Path $target -Force | Out-Null

try {
    # 1. Приостановка Filter и Worker: контейнеры и тома сохраняются.
    foreach ($service in @('filter', 'worker')) {
        $ids = @(docker compose ps -q $service)
        if ($ids.Count -gt 0 -and $ids[0]) {
            Invoke-Compose @('stop', $service)
            $paused += $service
            Write-Host ("Служба {0} приостановлена." -f $service)
        }
    }

    $pgId = Get-PostgresContainer

    # 2. Пароль передаётся через stdin, в командной строке его нет.
    New-Pgpass $postgresPassword

    $files = @()
    foreach ($database in $script:Databases.Keys) {
        $name = $script:Databases[$database]
        docker compose exec -T -e PGPASSFILE=$script:PgpassPath postgres sh -c (
            "pg_dump -h 127.0.0.1 -p 5432 -U postgres --no-password -Fc -d $database -f /tmp/$name")
        if ($LASTEXITCODE -ne 0) {
            throw ("pg_dump {0} завершился ошибкой" -f $database)
        }

        docker cp ("{0}:/tmp/{1}" -f $pgId, $name) (Join-Path $target $name) | Out-Null
        if ($LASTEXITCODE -ne 0) {
            throw ("не удалось забрать {0} из контейнера" -f $name)
        }

        $path = Join-Path $target $name
        $size = (Get-Item -LiteralPath $path).Length
        if ($size -le 0) {
            throw ("файл {0} пуст" -f $name)
        }
        $files += [ordered]@{
            database = $database
            file     = $name
            size     = $size
            sha256   = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLower()
        }
        Write-Host ("Сохранён {0} ({1} байт)." -f $name, $size)
    }

    # 3. Манифест копии: версия приложения и конфигурация без секретов.
    $manifest = [ordered]@{
        created_at  = (Get-Date).ToUniversalTime().ToString('o')
        app_version = '5.0.0'
        app_env     = $envValues['APP_ENV']
        postgres    = '15'
        files       = $files
    }
    $json = $manifest | ConvertTo-Json -Depth 6
    [System.IO.File]::WriteAllText((Join-Path $target 'backup_manifest.json'), $json,
        (New-Object System.Text.UTF8Encoding($false)))
    Write-Host ("Резервная копия готова: {0}" -f $target)
}
catch {
    Write-Error ("Резервное копирование не выполнено: {0}" -f $_.Exception.Message)
    exit 1
}
finally {
    Remove-TempFiles @('filter.dump', 'registry.dump')
    foreach ($service in $paused) {
        & docker compose start $service | Out-Null
        Write-Host ("Служба {0} возобновлена." -f $service)
    }
}
