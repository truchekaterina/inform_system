"""Операции с политиками и источниками, сводки каталога и доставки.
Необходимые данные администратор получает без чтения карточек журнала.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from src.common.db import Database
from src.common.errors import NotFound
from src.filter.domain.policy import PolicySnapshot
from src.filter.repositories.catalog import catalog

POLICY_LOCK_KEY = 7_401_005


def store_policy(conn, candidate: PolicySnapshot, author_id: UUID | None, *,
                 keep_existing: bool = False) -> None:
    """Делает `candidate` единственной активной версией политики.

    `keep_existing=True` сохраняет уже записанную строку с тем же номером
    (повторный bootstrap), но восстанавливает её активность.
    """
    version_id = candidate.version_id
    conn.execute("UPDATE policy_versions SET active = false WHERE active")
    conn.execute(
        "INSERT INTO policy_versions (version_id, created_by, created_at, phrases, "
        "output_markers, n, t_seconds, predicate_specs, content_hash, active) "
        "VALUES (%s, %s, clock_timestamp(), %s, %s, %s, %s, %s, %s, true)"
        + (" ON CONFLICT (version_id) DO NOTHING" if keep_existing else ""),
        (version_id, author_id, Jsonb(list(candidate.phrases)),
         Jsonb(list(candidate.markers)), candidate.n, candidate.t_seconds,
         Jsonb(candidate.specs()), candidate.content_hash()))
    if keep_existing:
        conn.execute("UPDATE policy_versions SET active = true WHERE version_id = %s",
                     (version_id,))


class AdminRepository:
    """Читает административные сводки и сохраняет изменения доверенных настроек с аудитом."""
    def __init__(self, db: Database) -> None:
        self._db = db

    # --- Политика ---------------------------------------------------------

    @staticmethod
    def lock_policy(conn) -> UUID | None:
        """После ожидания блокировки READ COMMITTED видит результат предыдущей публикации."""
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (POLICY_LOCK_KEY,))
        row = conn.execute("SELECT version_id FROM policy_versions WHERE active").fetchone()
        return row[0] if row else None

    def activate(self, conn, candidate: PolicySnapshot, author_id: UUID | None, comment: str | None) -> None:
        """Публикует новую версию политики и фиксирует автора в аудите."""
        store_policy(conn, candidate, author_id)
        self._audit(conn, author_id, "policy.create", candidate.version_id,
                    {"comment": comment, "content_hash": candidate.content_hash()})

    def active_policy(self) -> dict[str, Any] | None:
        """Читает действующую версию для отображения в разделе управления."""
        with self._db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT version_id, created_at, created_by, phrases, output_markers, n, "
                    "t_seconds, predicate_specs, content_hash FROM policy_versions "
                    "WHERE active")
                return cur.fetchone()

    def policy_versions(self, limit: int = 50) -> tuple[list[dict[str, Any]], int]:
        """Читает страницу истории и общее количество версий для навигации."""
        with self._db.transaction(readonly=True, isolation="REPEATABLE READ") as conn:
            total = conn.execute("SELECT count(*) FROM policy_versions").fetchone()[0]
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT version_id, created_at, created_by, n, t_seconds, content_hash, "
                    "active FROM policy_versions ORDER BY created_at DESC, version_id DESC LIMIT %s",
                    (limit,))
                return cur.fetchall(), total

    def policy_version(self, version_id: UUID) -> dict[str, Any] | None:
        """Восстанавливает параметры конкретной версии политики для просмотра."""
        with self._db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT version_id, created_at, created_by, phrases, output_markers, n, "
                    "t_seconds, predicate_specs, content_hash, active FROM policy_versions "
                    "WHERE version_id = %s", (version_id,))
                return cur.fetchone()

    # --- Источники (операторский CLI) ------------------------------------

    def set_source_state(self, source_id: str, active: bool,
                         actor_id: UUID | None) -> UUID:
        """Включает или отключает доверенный источник: новая версия manifest и аудит."""
        with self._db.transaction() as conn:
            row = conn.execute(
                "UPDATE sources SET active = %s, manifest_version = %s, "
                "updated_at = clock_timestamp() WHERE source_id = %s "
                "RETURNING manifest_version", (active, uuid4(), source_id)).fetchone()
            if row is None:
                raise NotFound("Источник не найден")
            self._audit(conn, actor_id, "source.state", None,
                        {"source_id": source_id, "active": active})
        return row[0]

    def catalog(self) -> dict:
        """Читает сводку документов и источников в общей транзакции."""
        with self._db.transaction(readonly=True, isolation="REPEATABLE READ") as conn:
            return catalog(conn)

    def list_sources(self) -> list[dict[str, Any]]:
        """Выбирает метаданные источников для административного API."""
        return self.catalog()["sources"]

    def list_documents(self, limit: int = 100) -> list[dict[str, Any]]:
        """Метаданные документов без текстов: только то, что нужно администратору."""
        limit = max(1, min(limit, 500))
        with self._db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT document_id, version_id, source_id, topic_id, title, claimed_hash, "
                    "indexed_at FROM documents ORDER BY source_id, document_id, version_id "
                    "LIMIT %s", (limit,))
                return cur.fetchall()

    def list_facts(self, limit: int = 100) -> list[dict[str, Any]]:
        """Возвращает ограниченный список фактов для просмотра без принятия решений о допуске."""
        limit = max(1, min(limit, 500))
        with self._db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    'SELECT fact_id, subject, predicate, "object" AS value, datatype, unit, '
                    "scope, source_id, valid_from, valid_to FROM knowledge_facts "
                    "ORDER BY subject, predicate LIMIT %s", (limit,))
                return cur.fetchall()

    def delivery_health(self) -> dict:
        """Сопоставляет давность сигнала Worker, ожидание очереди и результаты попыток."""
        with self._db.transaction(readonly=True) as conn:
            age, pending, last_error = conn.execute(
                "SELECT extract(epoch FROM now()-last_seen)::int, "
                "(SELECT extract(epoch FROM now()-min(e.created_at))::int FROM outbox o "
                "JOIN security_events e USING(event_id) WHERE o.state='pending'), "
                "(SELECT max(finished_at) FROM delivery_attempts WHERE outcome NOT IN "
                "('started','ack_verified')) FROM worker_heartbeat").fetchone()
        return {"heartbeat_age": age, "pending_age": pending, "last_error": last_error}

    def outbox_counts(self) -> dict[str, int]:
        """Группирует задачи по состоянию без раскрытия карточек администратору."""
        with self._db.transaction(readonly=True) as conn:
            return dict(conn.execute(
                "SELECT state, count(*) FROM outbox GROUP BY state ORDER BY state").fetchall())

    def _audit(self, conn, actor_id: UUID | None, action: str, target: UUID | None,
               details: dict[str, Any]) -> None:
        """Связывает изменение с его автором в транзакции административной операции."""
        conn.execute(
            "INSERT INTO audit_events (audit_id, created_at, actor_id, actor_type, action, "
            "target_id, outcome, details) "
            "VALUES (%s, clock_timestamp(), %s, 'user', %s, %s, 'success', %s)",
            (uuid4(), actor_id, action, str(target) if target else None, Jsonb(details)))

