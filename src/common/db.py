"""Пул соединений PostgreSQL. Пароль приходит из PGPASSWORD, conninfo его не содержит."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from psycopg import Connection, IsolationLevel
from psycopg_pool import ConnectionPool

from src.common.errors import Unavailable

_LEVELS = {
    "SERIALIZABLE": IsolationLevel.SERIALIZABLE,
    "REPEATABLE READ": IsolationLevel.REPEATABLE_READ,
    "READ COMMITTED": IsolationLevel.READ_COMMITTED,
    "READ UNCOMMITTED": IsolationLevel.READ_UNCOMMITTED,
}


class Database:
    """Управляет пулом одной роли PostgreSQL. Репозитории получают соединение на время транзакции."""
    def __init__(self, conninfo: str, *, name: str, min_size: int = 1, max_size: int = 8) -> None:
        self._name = name
        self._pool = ConnectionPool(conninfo, min_size=min_size, max_size=max_size, open=False,
                                    kwargs={"autocommit": False}, timeout=10)

    @property
    def name(self) -> str:
        return self._name

    def open(self) -> None:
        """Открывает пул и преобразует сбой подключения в ошибку доступности сервиса."""
        try:
            self._pool.open(wait=True, timeout=15)
        except Exception as exc:  # noqa: BLE001 - наружу уходит только факт недоступности
            raise Unavailable(f"база {self._name} недоступна") from exc

    def close(self) -> None:
        """Завершает работу пула при остановке процесса или команды."""
        self._pool.close()

    def ping(self) -> bool:
        """Проверяет возможность выполнить простой запрос без чтения прикладных таблиц."""
        try:
            with self._pool.connection(timeout=3) as conn:
                conn.execute("SELECT 1").fetchone()
            return True
        except Exception:  # noqa: BLE001
            return False

    @contextmanager
    def transaction(self, *, isolation: str | None = None,
                    readonly: bool = False) -> Iterator[Connection]:
        """Одна транзакция; блокировки и снимок живут до выхода из контекста."""
        try:
            with self._pool.connection(timeout=8) as conn:
                level = _LEVELS[isolation.upper()] if isolation else None
                conn.isolation_level = level
                conn.read_only = readonly
                try:
                    with conn.transaction():
                        yield conn
                finally:
                    conn.read_only = False
                    conn.isolation_level = None
        except psycopg.OperationalError as exc:
            raise Unavailable(f"база {self._name} недоступна") from exc