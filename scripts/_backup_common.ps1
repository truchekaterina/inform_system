# Общие функции скриптов резервного копирования и проверки восстановления.
# Подключается через `. scripts\_backup_common.ps1`; пароль всегда идёт через stdin.

$script:Root = Split-Path -Parent $PSScriptRoot
$script:Databases = [ordered]@{ filter_db = 'filter.dump'; registry_db = 'registry.dump' }
$script:PgpassPath = '/tmp/pg_backup.pgpass'

function Read-EnvFile([string]$path) {
    $values = @{}
    if (-not (Test-Path -LiteralPath $path)) {
        return $values
    }
    foreach ($line in Get-Content -LiteralPath $path -Encoding UTF8) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith('#') -or -not $trimmed.Contains('=')) {
            continue
        }
        $name, $value = $trimmed.Split('=', 2)
        $values[$name.Trim()] = $value.Trim()
    }
    return $values
}

function Get-PostgresPassword([string]$envPath) {
    $values = Read-EnvFile $envPath
    if (-not $values['POSTGRES_PASSWORD']) {
        throw 'POSTGRES_PASSWORD не найден в .env'
    }
    return $values['POSTGRES_PASSWORD']
}

function Get-PostgresContainer {
    $ids = @(docker compose ps -q postgres)
    if ($ids.Count -eq 0 -or -not $ids[0]) {
        throw 'контейнер postgres не запущен'
    }
    return $ids[0]
}

function New-Pgpass([string]$password) {
    # Хост и порт в строке pgpass обязаны совпадать с `-h`/`-p` команд: именно `127.0.0.1`,
    # иначе libpq не находит запись и запрашивает пароль интерактивно (скрипт зависает).
    $line = '127.0.0.1:5432:*:postgres:' + $password
    $line | docker compose exec -T postgres sh -c ("umask 077; cat > {0}" -f $script:PgpassPath)
    if ($LASTEXITCODE -ne 0) {
        throw 'не удалось подготовить PGPASSFILE'
    }
}

function Remove-TempFiles([string[]]$names) {
    $list = ($names | ForEach-Object { "/tmp/$_" }) -join ' '
    docker compose exec -T postgres sh -c ("rm -f {0} {1}" -f $script:PgpassPath, $list) 2>$null
}

function Invoke-Psql([string]$database, [string]$sql) {
    $output = $sql | docker compose exec -T -e PGPASSFILE=$script:PgpassPath postgres sh -c (
        "psql -h 127.0.0.1 -p 5432 -U postgres --no-password -d $database -tA -F '|' -v ON_ERROR_STOP=1")
    if ($LASTEXITCODE -ne 0) {
        throw ("psql не смог выполнить запрос к {0}" -f $database)
    }
    return @($output | Where-Object { $_ -ne '' })
}
