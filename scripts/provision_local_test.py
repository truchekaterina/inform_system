"""Подготовка локальных тестовых БД PostgreSQL без Docker."""
from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
ROLES = {"test_owner": "owner", "test_api": "api", "test_worker": "worker",
         "test_operator": "operator", "test_registry": "registry"}
# Миграции выдают права ролям целевой схемы; тестовые роли входят в эти группы.
GROUPS = {"filter_api": "api", "filter_worker": "worker", "filter_operator": "operator",
          "registry_service": "registry"}
DATABASES = ("filter_test", "registry_test")


def _secret() -> str:
    return secrets.token_urlsafe(18).replace("-", "A").replace("_", "A")


def main() -> int:
    password = os.environ.get("POSTGRES_SUPERUSER_PASSWORD")
    if not password:
        print("задайте POSTGRES_SUPERUSER_PASSWORD", file=sys.stderr)
        return 2
    host = os.environ.get("PGHOST", "127.0.0.1")
    port = int(os.environ.get("PGPORT", "5432"))
    lines = provision(host, port, password, reset=True)
    (ROOT / ".env.test").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("готово: .env.test")
    return 0


def provision(host: str, port: int, password: str, *, reset: bool = False) -> list[str]:
    secrets_map = {"owner": _secret(), "api": _secret(), "worker": _secret(),
                   "operator": _secret(), "registry": _secret()}
    with psycopg.connect(host=host, port=port, user="postgres", password=password,
                         dbname="postgres", autocommit=True) as conn:
        if reset:
            for database in DATABASES:
                conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(database)))
            for role in ROLES:
                conn.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))
        for role, key in ROLES.items():
            conn.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                sql.Identifier(role), sql.Literal(secrets_map[key])))
        groups = {row[0] for row in conn.execute("SELECT rolname FROM pg_roles")}
        for group in GROUPS:
            if group not in groups:
                conn.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(group)))
            conn.execute(sql.SQL("GRANT {} TO {}").format(
                sql.Identifier(group), sql.Identifier("test_" + GROUPS[group])))
        for database in DATABASES:
            conn.execute(sql.SQL("CREATE DATABASE {} OWNER test_owner").format(
                sql.Identifier(database)))
    with psycopg.connect(host=host, port=port, user="postgres", password=password,
                         dbname="filter_test", autocommit=True) as conn:
        conn.execute("CREATE EXTENSION vector WITH SCHEMA public")
    for database in DATABASES:
        with psycopg.connect(host=host, port=port, user="test_owner",
                             password=secrets_map["owner"], dbname=database,
                             autocommit=True) as conn:
            conn.execute("ALTER SCHEMA public OWNER TO test_owner")
            conn.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")

    sys.path.insert(0, str(ROOT))
    from scripts.migrate import apply

    base = f"host={host} port={port} user=test_owner"
    apply(f"{base} dbname=filter_test password={secrets_map['owner']}",
          ROOT / "sql" / "filter", "filter")
    apply(f"{base} dbname=registry_test password={secrets_map['owner']}",
          ROOT / "sql" / "registry", "registry")

    lines = [
        f"TEST_DATABASE_URL_FILTER=host={host} port={port} dbname=filter_test user=test_api",
        f"TEST_DATABASE_PASSWORD_FILTER={secrets_map['api']}",
        f"TEST_DATABASE_URL_WORKER=host={host} port={port} dbname=filter_test user=test_worker",
        f"TEST_DATABASE_PASSWORD_WORKER={secrets_map['worker']}",
        f"TEST_DATABASE_URL_OPERATOR=host={host} port={port} dbname=filter_test user=test_operator",
        f"TEST_DATABASE_PASSWORD_OPERATOR={secrets_map['operator']}",
        f"TEST_DATABASE_URL_REGISTRY=host={host} port={port} dbname=registry_test user=test_registry",
        f"TEST_DATABASE_PASSWORD_REGISTRY={secrets_map['registry']}",
        f"TEST_DATABASE_URL_MIGRATION_FILTER=host={host} port={port} dbname=filter_test user=test_owner",
        f"TEST_DATABASE_URL_MIGRATION_REGISTRY=host={host} port={port} dbname=registry_test user=test_owner",
        f"TEST_DATABASE_PASSWORD_OWNER={secrets_map['owner']}",
    ]
    return lines


if __name__ == "__main__":
    sys.exit(main())
