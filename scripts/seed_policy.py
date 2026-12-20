"""Установка правил из учебного комплекта."""
from __future__ import annotations

from uuid import UUID

from psycopg import sql
from psycopg.types.json import Jsonb
from src.filter.domain.policy import POLICY_LOCK_KEY, PolicySnapshot


def store_policy(conn, candidate: PolicySnapshot, author_id: UUID | None, *,
                 keep_existing: bool = False) -> None:
    """Делает `candidate` единственной активной версией политики.

    `keep_existing=True` сохраняет уже записанную строку с тем же номером
    (повторный bootstrap), но восстанавливает её активность.
    """
    version_id = candidate.version_id
    conn.execute("UPDATE policy_versions SET active = false WHERE active")
    conn.execute(
        sql.SQL("INSERT INTO policy_versions (version_id, created_by, created_at, phrases, "
        "output_markers, n, t_seconds, predicate_specs, content_hash, active) "
        "VALUES (%s, %s, clock_timestamp(), %s, %s, %s, %s, %s, %s, true){}").format(
            sql.SQL(" ON CONFLICT (version_id) DO NOTHING") if keep_existing else sql.SQL("")),
        (version_id, author_id, Jsonb(list(candidate.phrases)),
         Jsonb(list(candidate.markers)), candidate.n, candidate.t_seconds,
         Jsonb(candidate.specs()), candidate.content_hash()))
    if keep_existing:
        conn.execute("UPDATE policy_versions SET active = true WHERE version_id = %s",
                     (version_id,))


def lock_policy(conn) -> None:
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (POLICY_LOCK_KEY,))
