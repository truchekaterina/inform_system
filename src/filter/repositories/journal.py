"""История чата сотрудника и журнал событий ИБ для проверяющих."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from psycopg.rows import dict_row

from src.common.db import Database

MAX_PAGE = 100


_MESSAGE_SELECT = "SELECT request_id, created_at, topic_id, decision, question, visible_text FROM messages "


@dataclass(frozen=True)
class JournalItem:
    """Представление сообщения для истории без внутренних доказательств отказа."""
    request_id: UUID
    created_at: datetime
    topic_id: str | None
    decision: str
    question: str
    visible_text: str | None


@dataclass(frozen=True)
class EventItem:
    """Строка журнала с данными события и состоянием доставки."""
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


@dataclass(frozen=True)
class EventFilters:
    """Условия отбора для согласованного подсчёта и чтения событий."""
    user_id: UUID | None = None
    topic_id: str | None = None
    phrase: str | None = None
    reason_code: str | None = None
    level: str | None = None
    state: str | None = None
    date_from: datetime | None = None
    date_to: datetime | None = None
    before: datetime | None = None
    search: str = ""


def _event_query(filters: EventFilters) -> tuple[str, list[Any]]:
    """Собирает условия из известных полей, передавая пользовательские значения параметрами."""
    sql = " FROM security_events e LEFT JOIN outbox o ON o.event_id = e.event_id"
    clauses = []
    params = []
    for condition, value in (
        ("e.user_id = %s", filters.user_id), ("e.topic_id = %s", filters.topic_id),
        ("e.phrase = %s", filters.phrase), ("e.reason_code = %s", filters.reason_code),
        ("e.level = %s", filters.level), ("o.state = %s", filters.state),
        ("e.created_at >= %s", filters.date_from), ("e.created_at <= %s", filters.date_to),
        ("e.created_at < %s", filters.before),
    ):
        if value is not None:
            clauses.append(condition)
            params.append(value)
    if filters.search:
        clauses.append("strpos(lower(concat_ws(' ',e.event_id,e.request_id,e.topic_id,"
                       "e.reason_code,e.phrase)),lower(%s)) > 0")
        params.append(filters.search)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    return sql, params


class JournalRepository:
    """Разделяет чтение собственной истории, доступ к событиям и агрегаты мониторинга."""
    def __init__(self, db: Database) -> None:
        self._db = db

    def messages(self, limit: int) -> list[JournalItem]:
        """Читает последние обращения разных пользователей для защищённого журнала."""
        with self._db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    _MESSAGE_SELECT + "ORDER BY created_at DESC, request_id DESC LIMIT %s", (limit,))
                return [JournalItem(**row) for row in cur.fetchall()]

    def own_messages(self, user_id: UUID, *, limit: int = 50,
                     offset: int = 0) -> tuple[list[JournalItem], int]:
        """Собственная история сотрудника: страница и общее количество."""
        limit = max(1, min(limit, MAX_PAGE))
        offset = max(0, offset)
        with self._db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    _MESSAGE_SELECT + "WHERE user_id = %s "
                    "ORDER BY created_at DESC, request_id DESC LIMIT %s OFFSET %s",
                    (user_id, limit, offset))
                rows = cur.fetchall()
            total = conn.execute("SELECT count(*) FROM messages WHERE user_id = %s",
                                 (user_id,)).fetchone()[0]
        items = [JournalItem(**row) for row in rows]
        return items, int(total)

    def message(self, request_id: UUID, user_id: UUID) -> JournalItem | None:
        """Собственная реплика сотрудника; чужая не возвращается."""
        with self._db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    _MESSAGE_SELECT + "WHERE request_id = %s AND user_id = %s",
                    (request_id, user_id))
                row = cur.fetchone()
        if row is None:
            return None
        return JournalItem(**row)

    def events(self, filters: EventFilters, limit: int, offset: int, *, oldest: bool = False) -> tuple[list[EventItem], int]:
        """Возвращает страницу событий и размер выборки с теми же условиями."""
        order = "e.created_at ASC, e.event_id ASC" if oldest else "e.created_at DESC, e.event_id DESC"
        query, params = _event_query(filters)
        with self._db.transaction(readonly=True, isolation="REPEATABLE READ") as conn:
            total = conn.execute("SELECT count(*)" + query, params).fetchone()[0]
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT e.event_id, e.request_id, e.user_id, e.created_at, e.stage, "
                    "e.reason_code, e.level, e.topic_id, e.payload_hash, o.state AS delivery_state"
                    + query + " ORDER BY " + order + " LIMIT %s OFFSET %s",
                    [*params, limit, offset])
                return [EventItem(**row) for row in cur.fetchall()], total

    def summary(self, filters: EventFilters) -> dict:
        """Агрегирует отобранные события для сводки журнала."""
        query, params = _event_query(filters)
        with self._db.transaction(readonly=True) as conn:
            rows = conn.execute(
                "SELECT e.reason_code, e.level, o.state, count(*)" + query
                + " GROUP BY e.reason_code, e.level, o.state", params).fetchall()
        counts = {"counts_by_reason": {}, "counts_by_level": {}, "counts_by_state": {}}
        for reason, level, state, total in rows:
            for name, value in (("counts_by_reason", reason), ("counts_by_level", level),
                                ("counts_by_state", state)):
                if value is not None:
                    group = counts[name]
                    group[value] = group.get(value, 0) + total
        return counts

    def calls(self, event_id: UUID, limit: int, offset: int) -> list[dict]:
        """Читает журнал попыток доставки в привязке к событию."""
        with self._db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT call_id, event_id, attempt_no, cycle_no, started_at, finished_at, "
                    "http_status, outcome FROM delivery_attempts WHERE event_id = %s "
                    "ORDER BY attempt_no LIMIT %s OFFSET %s", (event_id, limit, offset))
                return cur.fetchall()

    def event_detail(self, event_id: UUID) -> dict[str, Any] | None:
        """Связывает неизменную карточку события с текущим состоянием очереди."""
        with self._db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT e.event_id, e.request_id, e.user_id, e.created_at, e.stage, "
                    "e.reason_code, e.level, e.topic_id, e.payload_hash, e.card, "
                    "o.state AS delivery_state, o.attempt_count, o.delivered_at, o.last_error, "
                    "(SELECT count(*) FROM delivery_attempts d WHERE d.event_id = e.event_id) "
                    "AS attempts FROM security_events e "
                    "LEFT JOIN outbox o ON o.event_id = e.event_id WHERE e.event_id = %s",
                    (event_id,))
                return cur.fetchone()

    # В журнале осмотр отличается от доставки. При чтении карточки
    # состояние очереди не меняется.
    def record_inspection(self, event_id: UUID, actor: UUID) -> None:
        """Записывает осмотр доставки с дополнительной проверкой активной роли в SQL."""
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO audit_events (audit_id,created_at,actor_id,actor_type,action,"
                "target_id,outcome) SELECT %s,now(),user_id,'user','delivery.inspect',%s,'success' "
                "FROM users WHERE user_id=%s AND role='specialist' AND active",
                (uuid4(), str(event_id), actor))

    def last_inspection(self, event_id: UUID):
        """Находит время последнего осмотра по записям аудита."""
        with self._db.transaction(readonly=True) as conn:
            return conn.execute("SELECT max(created_at) FROM audit_events "
                                "WHERE action='delivery.inspect' AND target_id=%s",
                                (str(event_id),)).fetchone()[0]

    def monitoring(self, since: datetime) -> dict[str, Any]:
        """Агрегирует обращения и отказы с указанного времени без текстов карточек."""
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
