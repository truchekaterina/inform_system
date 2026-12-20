"""История чата сотрудника и журнал событий ИБ для проверяющих."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from psycopg import sql
from psycopg.rows import dict_row

from src.common.canonical import payload_hash
from src.common.db import Database
from src.common.errors import Conflict, Forbidden, ValidationFailed
from src.filter.domain.external_transfer import sensitive_input
from src.filter.repositories.snapshot import load_policy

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
    review_status: str
    responsible: str | None
    legacy_transfer: bool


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
    review: str | None = None


_REVIEW_STATUS = ("CASE WHEN r.closed_at IS NOT NULL THEN 'closed' "
                  "WHEN r.event_id IS NOT NULL THEN 'working' "
                  "WHEN e.level IS NOT NULL THEN 'new' ELSE 'not_required' END")
_REVIEW_JOIN = (" LEFT JOIN event_reviews r ON r.event_id=e.event_id"
                " LEFT JOIN users u ON u.user_id=r.specialist_id")


def _event_query(filters: EventFilters) -> tuple[str, list[Any]]:
    """Собирает условия из известных полей, передавая пользовательские значения параметрами."""
    sql = " FROM security_events e LEFT JOIN outbox o ON o.event_id = e.event_id" + _REVIEW_JOIN
    clauses = []
    params = []
    for condition, value in (
        (_REVIEW_STATUS + " = %s", filters.review),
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

    def messages(self, limit: int, offset: int = 0) -> list[JournalItem]:
        """Читает последние обращения разных пользователей для защищённого журнала."""
        with self._db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT m.request_id, m.created_at, m.topic_id, m.decision, "
                    "coalesce(q.original, m.question) AS question, m.visible_text "
                    "FROM messages m LEFT JOIN specialist_questions q USING(request_id) "
                    "ORDER BY m.created_at DESC, m.request_id DESC LIMIT %s OFFSET %s",
                    (limit, offset))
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
        order = ("e.created_at ASC, e.event_id ASC" if oldest else
                 "CASE WHEN r.event_id IS NULL AND e.level='L4' THEN 0 "
                 "WHEN r.event_id IS NULL AND e.level='L3' THEN 1 ELSE 2 END, "
                 "e.created_at DESC, e.event_id DESC")
        query, params = _event_query(filters)
        with self._db.transaction(readonly=True, isolation="REPEATABLE READ") as conn:
            total = conn.execute("SELECT count(*)" + query, params).fetchone()[0]
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT e.event_id, e.request_id, e.user_id, e.created_at, e.stage, "
                    "e.reason_code, e.level, e.topic_id, e.payload_hash, o.state AS delivery_state, "
                    "e.evidence_refs ? 'external_transfer_denied' AS legacy_transfer, "
                    "u.login AS responsible, " + _REVIEW_STATUS + " AS review_status"
                    + query + " ORDER BY " + order + " LIMIT %s OFFSET %s",
                    [*params, limit, offset])
                return [EventItem(**row) for row in cur.fetchall()], total

    def summary(self, filters: EventFilters) -> dict:
        """Агрегирует отобранные события для сводки журнала."""
        query, params = _event_query(filters)
        with self._db.transaction(readonly=True) as conn:
            rows = conn.execute(
                "SELECT e.reason_code, e.level, o.state, count(*), " + _REVIEW_STATUS + query
                + " GROUP BY e.reason_code, e.level, o.state, 5", params).fetchall()
        counts = {"counts_by_reason": {}, "counts_by_level": {}, "counts_by_state": {}}
        counts["counts_by_review"] = {}
        for reason, level, state, total, review in rows:
            for name, value in (("counts_by_reason", reason), ("counts_by_level", level),
                                ("counts_by_state", state), ("counts_by_review", review)):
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
                    sql.SQL("SELECT e.event_id, e.request_id, e.user_id, e.created_at, e.stage, "
                    "e.reason_code, e.level, e.topic_id, e.payload_hash, e.card, "
                    "(SELECT login FROM users WHERE user_id = e.user_id) AS employee, "
                    "(SELECT original FROM specialist_questions WHERE request_id=e.request_id) "
                    "AS original_question, "
                    "o.state AS delivery_state, o.attempt_count, o.delivered_at, o.last_error, "
                    "u.login AS responsible, r.specialist_id, r.started_at, r.closed_at, "
                    "r.comment, r.result, p.n, p.t_seconds, {} AS review_status, "
                    "(SELECT count(*) FROM delivery_attempts d WHERE d.event_id = e.event_id) "
                    "AS attempts FROM security_events e "
                    "LEFT JOIN outbox o ON o.event_id = e.event_id "
                    "LEFT JOIN policy_versions p ON p.version_id=e.policy_version_id"
                    "{} WHERE e.event_id = %s").format(sql.SQL(_REVIEW_STATUS), sql.SQL(_REVIEW_JOIN)),
                    (event_id,))
                event = cur.fetchone()
                if event:
                    event["integrity_ok"] = payload_hash(event["card"]) == event["payload_hash"]
                return event

    def event_history(self, event_id: UUID) -> list:
        """Только действия над этой карточкой, без служебных данных аудита."""
        with self._db.transaction(readonly=True) as conn:
            return conn.execute(
                "SELECT created_at, action, actor_id FROM audit_events WHERE target_id=%s "
                "AND action IN ('review.start','review.close','delivery.inspect') "
                "ORDER BY created_at DESC LIMIT 100", (str(event_id),)).fetchall()


    # В журнале осмотр отличается от доставки. При чтении карточки
    # состояние очереди не меняется.
    def review(self, event_id: UUID, actor: UUID, *, result: str | None = None,
               comment: str | None = None) -> None:
        """Назначение и закрытие конкурируют за одну запись. Аудит фиксируется вместе с ней."""
        with self._db.transaction() as conn:
            if not conn.execute("SELECT 1 FROM users WHERE user_id=%s AND active "
                                "AND role='specialist'", (actor,)).fetchone():
                raise Forbidden("Действие не разрешено")
            if result is None:
                action = "review.start"
                changed = conn.execute(
                    "INSERT INTO event_reviews (event_id, specialist_id) "
                    "SELECT event_id, %s FROM security_events WHERE event_id=%s AND level IS NOT NULL "
                    "ON CONFLICT DO NOTHING RETURNING event_id", (actor, event_id))
            else:
                action = "review.close"
                note = (comment or "").strip()
                if (not note or len(note) > 500 or not note.isprintable()
                        or sensitive_input(note) or load_policy(conn).redact(note) != note):
                    raise ValidationFailed("Укажите краткий результат без персональных данных")
                changed = conn.execute(
                    "UPDATE event_reviews SET closed_at=clock_timestamp(), result=%s, comment=%s "
                    "WHERE event_id=%s AND specialist_id=%s AND closed_at IS NULL RETURNING event_id",
                    (result, note, event_id, actor))
            if not changed.fetchone():
                raise Conflict("Событие недоступно для этого перехода")
            conn.execute(
                "INSERT INTO audit_events (audit_id,created_at,actor_id,actor_type,action,"
                "target_id,outcome) VALUES (%s,clock_timestamp(),%s,'user',%s,%s,'success')",
                (uuid4(), actor, action, str(event_id)))

    def record_inspection(self, event_id: UUID, actor: UUID) -> None:
        """Записывает осмотр доставки с дополнительной проверкой активной роли в SQL."""
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO audit_events (audit_id,created_at,actor_id,actor_type,action,"
                "target_id,outcome) SELECT %s,clock_timestamp(),user_id,'user','delivery.inspect',%s,'success' "
                "FROM users WHERE user_id=%s AND role='specialist' AND active",
                (uuid4(), str(event_id), actor))

    def last_inspection(self, event_id: UUID):
        """Находит время последнего осмотра по записям аудита."""
        with self._db.transaction(readonly=True) as conn:
            return conn.execute("SELECT max(created_at) FROM audit_events "
                                "WHERE action='delivery.inspect' AND target_id=%s",
                                (str(event_id),)).fetchone()[0]

    def activity(self, now: datetime) -> list[dict]:
        """Восемь трёхчасовых интервалов за последние сутки, включая пустые."""
        start = now - timedelta(days=1)
        with self._db.transaction(readonly=True) as conn:
            rows = conn.execute(
                "SELECT floor(extract(epoch FROM (created_at - %s::timestamptz)) / 10800)::int, "
                "count(*), count(*) FILTER (WHERE decision='refused') FROM messages "
                "WHERE created_at >= %s AND created_at < %s GROUP BY 1", (start, start, now)
            ).fetchall()
        counts = {slot: (total, refused) for slot, total, refused in rows}
        activity = []
        for i in range(8):
            total, refused = counts.get(i, (0, 0))
            activity.append({"start": start + timedelta(hours=3 * i),
                             "total": total, "refused": refused})
        return activity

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
