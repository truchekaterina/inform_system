<#
.SYNOPSIS
    Проверка резервной копии: контрольные суммы и восстановление в тестовые базы.

.DESCRIPTION
    Копия восстанавливается в отдельные базы filter_restore_check и registry_restore_check
    (рабочие базы не затрагиваются), затем сравниваются количество записей, идентификаторы
    событий, хеши карточек, активная политика, manifest, граф, состояния очереди и
    подтверждения доставки. Worker для восстановленных данных не запускается.
#>
[CmdletBinding()]
param(
    [string]$BackupPath = ''
)

$ErrorActionPreference = 'Continue'
# Windows PowerShell 5.1 превращает stderr docker (прогресс exec/cp) в ошибки и при
# EAP=Stop прерывает скрипт после успешной команды. Внешние команды проверяются по
# $LASTEXITCODE; все отказы оформлены явными throw.
. (Join-Path $PSScriptRoot '_backup_common.ps1')
Set-Location $script:Root

$checks = @(
    @{ name = 'messages';          sql = 'SELECT count(*) FROM messages' },
    @{ name = 'security_events';   sql = 'SELECT count(*) FROM security_events' },
    @{ name = 'outbox';            sql = 'SELECT count(*) FROM outbox' },
    @{ name = 'delivery_attempts'; sql = 'SELECT count(*) FROM delivery_attempts' },
    @{ name = 'policy_versions';   sql = 'SELECT count(*) FROM policy_versions' },
    @{ name = 'knowledge_facts';   sql = 'SELECT count(*) FROM knowledge_facts' },
    @{ name = 'documents';         sql = 'SELECT count(*) FROM documents' },
    @{ name = 'sources';           sql = 'SELECT count(*) FROM sources' },
    @{ name = 'event_ids'
        sql = 'SELECT string_agg(event_id::text, '','' ORDER BY event_id) FROM security_events' },
    @{ name = 'card_hashes'
        sql = 'SELECT string_agg(event_id::text || '':'' || payload_hash, '','' ORDER BY event_id) FROM security_events' },
    @{ name = 'active_policy'
        sql = 'SELECT version_id::text || '':'' || content_hash FROM policy_versions WHERE active' },
    @{ name = 'manifest'
        sql = 'SELECT string_agg(source_id || '':'' || manifest_version::text || '':'' || manifest_hash, '','' ORDER BY source_id) FROM sources' },
    @{ name = 'graph';             sql = 'SELECT graph_version::text FROM graph_meta' },
    @{ name = 'outbox_states'
        sql = 'SELECT string_agg(state || '':'' || total::text, '','' ORDER BY state) FROM (SELECT state, count(*) AS total FROM outbox GROUP BY state) AS grouped' }
)

$registryChecks = @(
    @{ name = 'cards';             sql = 'SELECT count(*) FROM cards' },
    @{ name = 'deliveries';        sql = 'SELECT count(*) FROM deliveries' },
    @{ name = 'card_hashes'
        sql = 'SELECT string_agg(event_id::text || '':'' || payload_hash, '','' ORDER BY event_id) FROM cards' },
    @{ name = 'ack_states'
        sql = 'SELECT string_agg(event_id::text || '':'' || accepted_attempt::text, '','' ORDER BY event_id) FROM deliveries' }
)

if (-not $BackupPath) {
    $latest = Get-ChildItem -Directory (Join-Path $script:Root 'backups') -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending | Select-Object -First 1
    if (-not $latest) {
        throw 'резервные копии не найдены'
    }
    $BackupPath = $latest.FullName
}

$manifestPath = Join-Path $BackupPath 'backup_manifest.json'
if (-not (Test-Path -LiteralPath $manifestPath)) {
    throw 'в копии нет backup_manifest.json'
}
$manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json

# 1. Контрольные суммы файлов.
foreach ($item in $manifest.files) {
    $path = Join-Path $BackupPath $item.file
    if (-not (Test-Path -LiteralPath $path)) {
        throw ("нет файла {0}" -f $item.file)
    }
    $hash = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLower()
    if ($hash -ne $item.sha256) {
        throw ("контрольная сумма {0} не совпадает" -f $item.file)
    }
    Write-Host ("Контрольная сумма {0} верна." -f $item.file)
}

$pgId = Get-PostgresContainer
New-Pgpass (Get-PostgresPassword (Join-Path $script:Root '.env'))

$filterCheck = 'filter_restore_check'
$registryCheck = 'registry_restore_check'
$results = @()
$failures = 0

function Compare-Databases([string]$source, [string]$restored, $items) {
    foreach ($item in $items) {
        $expected = (Invoke-Psql $source $item.sql) -join "`n"
        $actual = (Invoke-Psql $restored $item.sql) -join "`n"
        $ok = $expected -eq $actual
        if (-not $ok) {
            $script:failures += 1
            Write-Host ("РАСХОЖДЕНИЕ {0}: ожидалось [{1}], получено [{2}]" -f `
                $item.name, $expected, $actual) -ForegroundColor Red
        }
        $script:results += [ordered]@{
            check  = $item.name
            source = $source
            target = $restored
            passed = $ok
            value  = $actual
        }
    }
}

try {
    # 2. Отдельные тестовые базы: рабочие базы не затрагиваются.
    foreach ($pair in @(@{ db = 'filter_db'; check = $filterCheck },
                        @{ db = 'registry_db'; check = $registryCheck })) {
        Invoke-Psql 'postgres' ("DROP DATABASE IF EXISTS {0}" -f $pair.check) | Out-Null
        Invoke-Psql 'postgres' ("CREATE DATABASE {0}" -f $pair.check) | Out-Null
    }

    # 3. Восстановление обеих баз.
    foreach ($database in $script:Databases.Keys) {
        $name = $script:Databases[$database]
        $check = if ($database -eq 'filter_db') { $filterCheck } else { $registryCheck }
        docker cp (Join-Path $BackupPath $name) ("{0}:/tmp/{1}" -f $pgId, $name) | Out-Null
        if ($LASTEXITCODE -ne 0) {
            throw ("не удалось передать {0} в контейнер" -f $name)
        }
        docker compose exec -T -e PGPASSFILE=$script:PgpassPath postgres sh -c (
            "pg_restore -h 127.0.0.1 -p 5432 -U postgres --no-password -d $check --no-owner --no-privileges /tmp/$name")
        if ($LASTEXITCODE -ne 0) {
            throw ("pg_restore {0} завершился ошибкой" -f $database)
        }
        Write-Host ("База {0} восстановлена в {1}." -f $database, $check)
    }

    # 4-9. Сверка записей, событий, хешей, политики, manifest, графа и очередей.
    Compare-Databases 'filter_db' $filterCheck $checks
    Compare-Databases 'registry_db' $registryCheck $registryChecks

    $report = [ordered]@{
        checked_at = (Get-Date).ToUniversalTime().ToString('o')
        backup     = $BackupPath
        passed     = ($failures -eq 0)
        checks     = $results
    }
    $json = $report | ConvertTo-Json -Depth 6
    [System.IO.File]::WriteAllText((Join-Path $BackupPath 'restore_check.json'), $json,
        (New-Object System.Text.UTF8Encoding($false)))
}
finally {
    foreach ($check in @($filterCheck, $registryCheck)) {
        Invoke-Psql 'postgres' ("DROP DATABASE IF EXISTS {0}" -f $check) | Out-Null
    }
    Remove-TempFiles @('filter.dump', 'registry.dump')
}

if ($failures -gt 0) {
    Write-Host ("Проверка не пройдена: расхождений {0}." -f $failures) -ForegroundColor Red
    exit 1
}
Write-Host 'Проверка восстановления пройдена: данные совпадают.'

