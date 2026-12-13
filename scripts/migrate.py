"""Применение SQL-миграций к filter_db и registry_db с журналом версий."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import psycopg
from psycopg import pq

ROOT = Path(__file__).resolve().parents[1]
SQL_DIR = ROOT / "sql"

LEDGER = (
    "CREATE TABLE IF NOT EXISTS schema_migrations ("
    " name text PRIMARY KEY,"
    " applied_at timestamptz NOT NULL DEFAULT clock_timestamp())"
)


class MigrationError(RuntimeError):
    """Останавливает применение схемы при нарушении условий миграции."""
    pass


def apply(conninfo: str, folder: Path, label: str) -> list[str]:
    """Применяет файлы по порядку, пропуская имена из schema_migrations.
    Журнал хранит имена и время, поэтому изменение уже применённого SQL
    не обновит существующую базу. Для изменений нужен новый файл.
    """
    applied: list[str] = []
    with psycopg.connect(conninfo, autocommit=True) as conn:
        conn.execute(LEDGER)
        done = {row[0] for row in conn.execute("SELECT name FROM schema_migrations")}
        for path in sorted(folder.glob("*.sql")):
            if path.name in done:
                continue
            sql = path.read_text(encoding="utf-8")
            result = conn.pgconn.exec_(sql.encode("utf-8"))
            if result.status != pq.ExecStatus.COMMAND_OK:
                message = result.error_message.decode("utf-8", "replace")
                raise MigrationError(f"{label}/{path.name}: {message}")
            conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
            applied.append(f"{label}/{path.name}")
    return applied


def main(argv: list[str] | None = None) -> int:
    """Запускает миграции двух баз с их отдельными подключениями."""
    parser = argparse.ArgumentParser(description="Миграции filter_db и registry_db")
    parser.add_argument("--filter", default=os.environ.get("DATABASE_URL_MIGRATION_FILTER"),
                        help="conninfo filter_db")
    parser.add_argument("--registry", default=os.environ.get("DATABASE_URL_MIGRATION_REGISTRY"),
                        help="conninfo registry_db")
    args = parser.parse_args(argv)
    if not args.filter and not args.registry:
        parser.error("нужен хотя бы один conninfo (--filter/--registry или переменные окружения)")
    try:
        for conninfo, folder, label in ((args.filter, SQL_DIR / "filter", "filter"),
                                        (args.registry, SQL_DIR / "registry", "registry")):
            if not conninfo:
                continue
            for name in apply(conninfo, folder, label):
                print(f"applied {name}")
    except MigrationError as exc:
        print(f"migration_failed {exc}", file=sys.stderr)
        return 1
    except psycopg.Error as exc:
        print(f"database_error {exc.__class__.__name__}", file=sys.stderr)
        return 1
    print("migrations_ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
