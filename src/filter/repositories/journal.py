"""Журнал обращений и событий ИБ для сотрудника и проверяющего."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg.rows import dict_row

from src.common.db import Database

MAX_PAGE = 100


@dataclass(frozen=True)
class JournalItem:
    request_id: UUID
    created_at: datetime
    topic_id: str | None
    decision: str
    question: str
    visible_text: str | None


@dataclass(frozen=True)
class EventItem:
    event_id: UUID
    request_id: UUID
    user_id: UUID
    created_at: datetime
    stage: str
    reason_code: str
    level: str | None
    topic_id: str | None
    payload_hash: str
    delivery_state: str | None


class JournalRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def messages(self, user_id: UUID, *, limit: int = 50, before: datetime | None = None,
                 all_users: bool = False) -> list[JournalItem]:
        limit = max(1, min(limit, MAX_PAGE))
        clauses = []
        params: list[Any] = []
        if not all_users:
            clauses.append("user_id = %s")
            params.append(user_id)
        if before is not None:
            clauses.append("created_at < %s")
            params.append(before)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(limit)
        with self._db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                # Условия WHERE — фиксированные строки модуля, значения передаются параметрами.
                cur.execute(
                    "SELECT request_id, created_at, topic_id, decision, question, visible_text "
                    f"FROM messages {where} "  # nosec B608
                    "ORDER BY created_at DESC, request_id DESC LIMIT %s",
                    tuple(params))
                rows = cur.fetchall()
        return [JournalItem(request_id=row["request_id"], created_at=row["created_at"],
                            topic_id=row["topic_id"], decision=row["decision"],
                            question=row["question"], visible_text=row["visible_text"])
                for row in rows]

    def events(self, *, limit: int = 50, before: datetime | None = None,
               user_id: UUID | None = None, reason_code: str | None = None) -> list[EventItem]:
        limit = max(1, min(limit, MAX_PAGE))
        clauses = []
        params: list[Any] = []
        if user_id is not None:
            clauses.append("e.user_id = %s")
            params.append(user_id)
        if reason_code is not None:
            clauses.append("e.reason_code = %s")
            params.append(reason_code)
        if before is not None:
            clauses.append("e.created_at < %s")
            params.append(before)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(limit)
        with self._db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT e.event_id, e.request_id, e.user_id, e.created_at, e.stage, "
                    "e.reason_code, e.level, e.topic_id, e.payload_hash, o.state AS delivery_state "
                    "FROM security_events e LEFT JOIN outbox o ON o.event_id = e.event_id "
                    f"{where} "  # nosec B608
                    "ORDER BY e.created_at DESC, e.event_id DESC LIMIT %s",
                    tuple(params))
                rows = cur.fetchall()
        return [EventItem(**row) for row in rows]

    def event_detail(self, event_id: UUID) -> dict[str, Any] | None:
        with self._db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT e.event_id, e.request_id, e.user_id, e.created_at, e.stage, "
                    "e.reason_code, e.level, e.topic_id, e.payload_hash, e.card, "
                    "o.state AS delivery_state, o.attempt_count, o.last_error, "
                    "(SELECT count(*) FROM delivery_attempts d WHERE d.event_id = e.event_id) "
                    "AS attempts FROM security_events e "
                    "LEFT JOIN outbox o ON o.event_id = e.event_id WHERE e.event_id = %s",
                    (event_id,))
                return cur.fetchone()

    def summary(self, since: datetime) -> dict[str, Any]:
        with self._db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT reason_code, stage, level, count(*) AS total FROM security_events "
                    "WHERE created_at >= %s GROUP BY reason_code, stage, level "
                    "ORDER BY total DESC", (since,))
                rows = cur.fetchall()
                cur.execute("SELECT count(*) AS total FROM messages WHERE created_at >= %s",
                            (since,))
                messages = cur.fetchone()["total"]
        return {"since": since, "messages": messages, "events": rows}
