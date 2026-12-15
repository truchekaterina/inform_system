"""Применение SQL-миграций к filter_db и registry_db с журналом версий."""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

import psycopg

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


def _body(sql: str) -> str:
    """Снимаем только внешнюю пару старых файлов. BEGIN внутри PL/pgSQL остаётся."""
    start = re.match(r"\s*(?:--[^\n]*\n\s*)*BEGIN\s*;", sql, re.I)
    end = re.search(r"\bCOMMIT\s*;\s*\Z", sql, re.I | re.M)
    if start and end:
        sql = sql[start.end():end.start()]
    if re.search(r"(?:^|;)\s*(?:BEGIN|COMMIT|ROLLBACK|START TRANSACTION)\s*;", sql, re.I | re.M):
        raise MigrationError("Внутреннее управление транзакцией в миграции запрещено")
    return sql


def apply(conninfo: str, folder: Path, label: str) -> list[str]:
    """Блокировка соединения действует между файлами и снимается при разрыве связи."""
    applied = []
    with psycopg.connect(conninfo, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(7401006)")
        conn.execute(LEDGER)
        done = {row[0] for row in conn.execute("SELECT name FROM schema_migrations")}
        for path in sorted(folder.glob("*.sql")):
            if path.name in done:
                continue
            try:
                with conn.transaction():
                    conn.execute(_body(path.read_text(encoding="utf-8")))
                    conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
            except psycopg.Error as exc:
                raise MigrationError(f"{label}/{path.name}: {exc.__class__.__name__}") from exc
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
