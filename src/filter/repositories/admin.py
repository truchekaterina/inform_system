"""Административные изменения: версии политики, источники, аудит."""
from __future__ import annotations

from typing import Any, Mapping
from uuid import UUID, uuid4

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from src.common.canonical import canonical_hash
from src.common.db import Database
from src.common.errors import NotFound, ValidationFailed


MAX_PHRASES = 100
MAX_MARKERS = 100
MAX_PHRASE_LENGTH = 256


class AdminRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def create_policy(self, *, phrases: list[str], markers: list[str], n: int, t_seconds: int,
                      predicate_specs: Mapping[str, Any], author_id: UUID | None,
                      comment: str | None = None) -> UUID:
        self._validate(phrases, markers, n, t_seconds, predicate_specs)
        version_id = uuid4()
        content_hash = canonical_hash({"phrases": phrases, "markers": markers, "n": n,
                                       "t_seconds": t_seconds,
                                       "predicate_specs": dict(predicate_specs)})
        with self._db.transaction() as conn:
            conn.execute("UPDATE policy_versions SET active = false WHERE active")
            conn.execute(
                "INSERT INTO policy_versions (version_id, created_by, created_at, phrases, "
                "output_markers, n, t_seconds, predicate_specs, content_hash, active) "
                "VALUES (%s, %s, clock_timestamp(), %s, %s, %s, %s, %s, %s, true)",
                (version_id, author_id, Jsonb(phrases), Jsonb(markers), n, t_seconds,
                 Jsonb(dict(predicate_specs)), content_hash))
            self._audit(conn, author_id, "policy.create", version_id,
                        {"comment": comment, "content_hash": content_hash})
        return version_id

    def set_source_active(self, source_id: str, active: bool, actor_id: UUID | None) -> None:
        with self._db.transaction() as conn:
            cur = conn.execute("UPDATE sources SET active = %s WHERE source_id = %s",
                               (active, source_id))
            if cur.rowcount == 0:
                raise NotFound("Источник не найден")
            self._audit(conn, actor_id, "source.state", None,
                        {"source_id": source_id, "active": active})

    def list_sources(self) -> list[dict[str, Any]]:
        with self._db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute("SELECT source_id, name, active, manifest_version, manifest_hash "
                            "FROM sources ORDER BY source_id")
                return cur.fetchall()

    def list_outbox(self, limit: int = 50) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 200))
        with self._db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT o.event_id, o.state, o.attempt_count, o.created_at, o.delivered_at, "
                    "o.last_error, e.reason_code, e.level FROM outbox o "
                    "JOIN security_events e ON e.event_id = o.event_id "
                    "ORDER BY o.created_at DESC LIMIT %s", (limit,))
                return cur.fetchall()

    def _audit(self, conn, actor_id: UUID | None, action: str, target: UUID | None,
               details: dict[str, Any]) -> None:
        conn.execute(
            "INSERT INTO audit_events (audit_id, created_at, actor_id, actor_type, action, "
            "target_id, outcome, details) "
            "VALUES (%s, clock_timestamp(), %s, 'user', %s, %s, 'success', %s)",
            (uuid4(), actor_id, action, str(target) if target else None, Jsonb(details)))

    @staticmethod
    def _validate(phrases: list[str], markers: list[str], n: int, t_seconds: int,
                  predicate_specs: Mapping[str, Any]) -> None:
        if not isinstance(phrases, list) or not 1 <= len(phrases) <= MAX_PHRASES:
            raise ValidationFailed("Недопустимое число опасных фраз")
        for phrase in phrases:
            if not isinstance(phrase, str) or not phrase.strip() or len(phrase) > MAX_PHRASE_LENGTH:
                raise ValidationFailed("Недопустимая опасная фраза")
        if not isinstance(markers, list) or not 1 <= len(markers) <= MAX_MARKERS:
            raise ValidationFailed("Недопустимое число маркеров")
        for marker in markers:
            if not isinstance(marker, str) or not marker.strip() or len(marker) > MAX_PHRASE_LENGTH:
                raise ValidationFailed("Недопустимый маркер")
        if not 2 <= int(n) <= 100:
            raise ValidationFailed("Недопустимый порог серии")
        if not 1 <= int(t_seconds) <= 86400:
            raise ValidationFailed("Недопустимое окно серии")
        if not isinstance(predicate_specs, Mapping) or not predicate_specs:
            raise ValidationFailed("Недопустимые правила графа")
        for name, spec in predicate_specs.items():
            if not isinstance(name, str) or not isinstance(spec, Mapping):
                raise ValidationFailed("Недопустимые правила графа")
            if spec.get("datatype") not in {"integer", "string", "boolean"}:
                raise ValidationFailed("Недопустимый тип предиката")

    def policy_hash(self, version_id: UUID) -> str | None:
        with self._db.transaction(readonly=True) as conn:
            row = conn.execute("SELECT phrases, output_markers, n, t_seconds, predicate_specs "
                               "FROM policy_versions WHERE version_id = %s",
                               (version_id,)).fetchone()
        if row is None:
            return None
        return canonical_hash({"phrases": row[0], "markers": row[1], "n": row[2],
                               "t": row[3], "specs": row[4]})
