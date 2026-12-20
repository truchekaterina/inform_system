"""Правило C: подсчёт серии отказов L3/L4 в окне T для пары «пользователь + тема».

Модуль выделен из репозитория обращений: SQL серии и ограничение истории
карточки не смешиваются с переходами состояния сообщения.
"""
from __future__ import annotations

import json
from datetime import datetime
from hashlib import sha256
from typing import Any
from uuid import UUID

from psycopg import Connection, sql
from psycopg.rows import dict_row

from src.filter.domain.card import build_prior_event
from src.filter.domain.limits import MAX_PRIOR_EVENTS
from src.filter.domain.policy import PolicySnapshot
from src.filter.domain.refusal_rules import LEVEL_REASONS

PRIOR_BYTES_LIMIT = 1_900_000
SERIES_REASONS = tuple(LEVEL_REASONS)
SERIES_WINDOW_FILTER = """
    WHERE user_id = %s
      AND topic_id IS NOT DISTINCT FROM %s
      AND reason_code = ANY(%s)
      AND level IS NOT NULL
      AND created_at <= %s
      AND created_at > %s - make_interval(secs => %s)
"""


def lock_key(user_id: UUID, topic_id: str | None) -> tuple[int, int]:
    """Получает пару числовых ключей блокировки из пользователя и темы серии."""
    digest = sha256(f"{user_id}:{topic_id}".encode()).digest()
    return (int.from_bytes(digest[:4], "big", signed=True),
            int.from_bytes(digest[4:8], "big", signed=True))


def lock_series(conn: Connection, user_id: UUID, topic_id: str | None) -> None:
    """Сериализует подсчёт пары «пользователь + тема» до конца транзакции."""
    conn.execute("SELECT pg_advisory_xact_lock(%s, %s)", lock_key(user_id, topic_id))


def _series_params(user_id: UUID, topic_id: str | None, policy: PolicySnapshot,
                   now: datetime) -> tuple[Any, ...]:
    return (user_id, topic_id, list(SERIES_REASONS), now, now, policy.t_seconds)


def window_count(conn: Connection, user_id: UUID, topic_id: str | None,
                 policy: PolicySnapshot, now: datetime) -> int:
    """Возвращает число событий серии до добавления текущего отказа."""
    query = sql.SQL("SELECT count(*) FROM security_events {}").format(sql.SQL(SERIES_WINDOW_FILTER))
    row = conn.execute(query, _series_params(user_id, topic_id, policy, now)).fetchone()
    return int(row[0])


def prior_events(conn: Connection, user_id: UUID, topic_id: str | None,
                 policy: PolicySnapshot, now: datetime) -> tuple[list[dict[str, Any]], bool]:
    """Выбирает недавние события по тому же условию и отмечает усечение истории."""
    query = sql.SQL("SELECT event_id, created_at, phrase, excerpt FROM security_events {} "
                    "ORDER BY created_at DESC, event_id DESC LIMIT %s").format(sql.SQL(SERIES_WINDOW_FILTER))
    params = _series_params(user_id, topic_id, policy, now) + (MAX_PRIOR_EVENTS + 1,)
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(query, params)
        rows = cur.fetchall()
    truncated = len(rows) > MAX_PRIOR_EVENTS
    rows = rows[:MAX_PRIOR_EVENTS]
    kept: list[dict[str, Any]] = []
    total = 0
    for row in rows:  # от свежих к старым: при переполнении отбрасываем старые
        item = build_prior_event(row["event_id"], row["created_at"],
                                 row["phrase"] or "", row["excerpt"] or "")
        size = len(json.dumps(item, ensure_ascii=False).encode("utf-8"))
        if total + size > PRIOR_BYTES_LIMIT:
            truncated = True
            break
        kept.append(item)
        total += size
    kept.reverse()  # в карточке история упорядочена по времени и UUID
    return kept, truncated
