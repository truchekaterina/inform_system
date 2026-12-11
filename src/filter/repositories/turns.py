"""Запись сообщений, событий ИБ и задач очереди одной транзакцией."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from src.common.canonical import payload_hash
from src.common.db import Database
from src.common.errors import Conflict
from src.filter.domain.admission import AdmissionDecision, PolicySnapshot, TurnSnapshot
from src.filter.domain.card import build_card, build_prior_event
from src.filter.domain.levels import level_for_count
from src.filter.repositories import snapshot as snapshot_repo


PRIOR_EVENTS_LIMIT = 1000
PRIOR_BYTES_LIMIT = 1_900_000
DEFAULT_VISIBLE = "Ответ отклонён"
LEVEL_REASONS = ("danger_phrase", "topic_burst")


@dataclass(frozen=True)
class StoredMessage:
    request_id: UUID
    user_id: UUID
    question: str
    created_at: datetime
    decision: str
    visible_text: str | None
    topic_id: str | None


@dataclass(frozen=True)
class RefusalRecord:
    request_id: UUID
    user_id: UUID
    question: str
    topic_id: str | None
    policy: PolicySnapshot | None
    reason_code: str
    phrase: str | None = None
    excerpt: str | None = None
    evidence: tuple[str, ...] = ()

    @property
    def decision(self) -> str:
        return "technical_error" if self.reason_code == "technical_error" else "refused"

    @property
    def visible_text(self) -> str | None:
        return None if self.reason_code == "technical_error" else DEFAULT_VISIBLE


def _lock_key(user_id: UUID, topic_id: str | None) -> tuple[int, int]:
    digest = sha256(f"{user_id}:{topic_id}".encode("utf-8")).digest()
    return (int.from_bytes(digest[:4], "big", signed=True),
            int.from_bytes(digest[4:8], "big", signed=True))


class ChatRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def load(self, question: str) -> TurnSnapshot:
        with self._db.transaction(isolation="REPEATABLE READ", readonly=True) as conn:
            now = conn.execute("SELECT clock_timestamp() AS now").fetchone()[0]
            return snapshot_repo.load_snapshot(conn, question, now)

    def existing(self, request_id: UUID, user_id: UUID) -> StoredMessage | None:
        with self._db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute("SELECT request_id, user_id, question, created_at, decision, "
                            "visible_text, topic_id FROM messages "
                            "WHERE request_id = %s AND user_id = %s", (request_id, user_id))
                row = cur.fetchone()
        if row is None:
            return None
        return StoredMessage(request_id=row["request_id"], user_id=row["user_id"],
                             question=row["question"], created_at=row["created_at"],
                             decision=row["decision"], visible_text=row["visible_text"],
                             topic_id=row["topic_id"])

    def record_refusal(self, record: RefusalRecord) -> Any:
        try:
            with self._db.transaction() as conn:
                reason_code = record.reason_code
                level: str | None = None
                evidence = list(record.evidence)
                prior: list[dict[str, Any]] = []
                truncated = False
                if record.reason_code == "danger_phrase":
                    policy = record.policy
                    if policy is None:
                        raise ValueError("policy_required")
                    # Блокировка пары user/topic до получения серверного времени (ТЗ D.4).
                    conn.execute("SELECT pg_advisory_xact_lock(%s, %s)",
                                 _lock_key(record.user_id, record.topic_id))
                    now = conn.execute("SELECT clock_timestamp() AS now").fetchone()[0]
                    count = self._window_count(conn, record.user_id, record.topic_id,
                                               policy, now)
                    level = level_for_count(count + 1, policy.n)
                    if record.phrase:
                        digest = sha256(record.phrase.encode("utf-8")).hexdigest()[:16]
                        evidence.append(f"phrase:{digest}")
                    if level == "L4":
                        reason_code = "topic_burst"
                        prior, truncated = self._prior_events(
                            conn, record.user_id, record.topic_id, policy, now)
                        evidence = [item["prior_event_id"] for item in prior] or evidence
                else:
                    now = conn.execute("SELECT clock_timestamp() AS now").fetchone()[0]
                event_id = uuid4()
                policy_version_id = record.policy.version_id if record.policy else None
                card = build_card(
                    event_id=event_id, request_id=record.request_id, user_id=record.user_id,
                    topic_id=record.topic_id, policy_version_id=policy_version_id,
                    created_at=now, reason_code=reason_code, question=record.question,
                    phrase=record.phrase, excerpt=record.excerpt, evidence_refs=evidence,
                    prior_events=prior, prior_truncated=truncated)
                self._write(conn, record, card, event_id, now)
                return now
        except psycopg.errors.UniqueViolation:
            raise Conflict("Событие для запроса уже зарегистрировано") from None

    def _window_count(self, conn: Connection, user_id: UUID, topic_id: str | None,
                      policy: PolicySnapshot, now: Any) -> int:
        """Считает только ранее записанные L3/L4 пары user/topic в окне (t−T, t]."""
        row = conn.execute(
            "SELECT count(*) AS total FROM security_events "
            "WHERE user_id = %s AND topic_id IS NOT DISTINCT FROM %s "
            "AND reason_code = ANY(%s) AND level IS NOT NULL "
            "AND created_at <= %s "
            "AND created_at > %s - make_interval(secs => %s)",
            (user_id, topic_id, list(LEVEL_REASONS), now, now, policy.t_seconds)).fetchone()
        return int(row[0])

    def _prior_events(self, conn: Connection, user_id: UUID, topic_id: str | None,
                      policy: PolicySnapshot, now: Any) -> tuple[list[dict[str, Any]], bool]:
        """Возвращает до 1000 последних снимков серии; при обрезке — самые свежие."""
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT event_id, created_at, phrase, excerpt FROM security_events "
                "WHERE user_id = %s AND topic_id IS NOT DISTINCT FROM %s "
                "AND reason_code = ANY(%s) AND level IS NOT NULL AND created_at <= %s "
                "AND created_at > %s - make_interval(secs => %s) "
                "ORDER BY created_at DESC, event_id DESC LIMIT %s",
                (user_id, topic_id, list(LEVEL_REASONS), now, now, policy.t_seconds,
                 PRIOR_EVENTS_LIMIT + 1))
            rows = cur.fetchall()
        truncated = len(rows) > PRIOR_EVENTS_LIMIT
        rows = rows[:PRIOR_EVENTS_LIMIT]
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

    def _write(self, conn: Connection, record: RefusalRecord, card: dict[str, Any],
               event_id: UUID, now: Any) -> None:
        """Пишет сообщение, событие и задачу очереди, не перезаписывая чужое обращение.

        `ON CONFLICT ... WHERE` разрешает обновление только активной генерации того же
        пользователя с тем же вопросом: запись в состоянии `pass`/`refused`/`technical_error`
        и запись другого пользователя остаются неизменными (ТЗ D.5, правило B).
        """
        applied = conn.execute(
            "INSERT INTO messages (request_id, user_id, topic_id, policy_version_id, created_at, "
            "finished_at, question, visible_text, decision, context_hash, snapshot_refs) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NULL, NULL) "
            "ON CONFLICT (request_id) DO UPDATE SET decision = EXCLUDED.decision, "
            "visible_text = EXCLUDED.visible_text, finished_at = EXCLUDED.finished_at, "
            "topic_id = EXCLUDED.topic_id, policy_version_id = EXCLUDED.policy_version_id "
            "WHERE messages.user_id = EXCLUDED.user_id "
            "AND messages.question = EXCLUDED.question "
            "AND messages.decision = 'generating' "
            "RETURNING request_id",
            (record.request_id, record.user_id, record.topic_id,
             record.policy.version_id if record.policy else None, now,
             now, record.question, record.visible_text, record.decision)).fetchone()
        if applied is None:
            raise Conflict("Обращение с этим request_id уже завершено "
                           "или принадлежит другому пользователю")
        digest = payload_hash(card)
        conn.execute(
            "INSERT INTO security_events (event_id, request_id, user_id, topic_id, "
            "policy_version_id, created_at, stage, reason_code, level, phrase, excerpt, "
            "evidence_refs, prior_events, prior_truncated, payload_hash, card) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (event_id, record.request_id, record.user_id, record.topic_id,
             record.policy.version_id if record.policy else None, now, card["stage"],
             card["reason_code"], card["level"],
             card["phrase"], card["excerpt"], Jsonb(card["evidence_refs"]),
             Jsonb(card["prior_events"]), card["prior_truncated"], digest, Jsonb(card)))
        conn.execute("INSERT INTO outbox (event_id, state) VALUES (%s, 'pending')", (event_id,))

    def mark_generating(self, decision: AdmissionDecision, user_id: UUID,
                        question: str) -> None:
        try:
            with self._db.transaction() as conn:
                conn.execute(
                    "INSERT INTO messages (request_id, user_id, topic_id, policy_version_id, "
                    "created_at, question, decision, context_hash, snapshot_refs) "
                    "VALUES (%s, %s, %s, %s, clock_timestamp(), %s, 'generating', %s, %s)",
                    (decision.request_id, user_id, decision.topic_id,
                     decision.policy_version_id, question, decision.context_hash,
                     Jsonb(dict(decision.snapshot_refs))))
        except psycopg.errors.UniqueViolation:
            raise Conflict("Повторный идентификатор запроса") from None

    def mark_answer(self, request_id: UUID, user_id: UUID, text: str) -> datetime | None:
        """Фиксирует ответ. `None` — генерация отменена или принадлежит другому обращению."""
        with self._db.transaction() as conn:
            row = conn.execute(
                "UPDATE messages SET decision = 'pass', visible_text = %s, "
                "finished_at = clock_timestamp() "
                "WHERE request_id = %s AND user_id = %s AND decision = 'generating' "
                "RETURNING created_at", (text, request_id, user_id)).fetchone()
        return row[0] if row else None

    def mark_output_blocked(self, request_id: UUID, user_id: UUID) -> datetime | None:
        """Выходной контроль (Т-21): `technical_error` и аудит `output_blocked` без карточки."""
        with self._db.transaction() as conn:
            row = conn.execute(
                "UPDATE messages SET decision = 'technical_error', "
                "finished_at = clock_timestamp() "
                "WHERE request_id = %s AND user_id = %s AND decision = 'generating' "
                "RETURNING created_at", (request_id, user_id)).fetchone()
            if row is None:
                return None
            conn.execute(
                "INSERT INTO audit_events (audit_id, created_at, actor_id, actor_type, action, "
                "target_id, outcome, details) "
                "VALUES (%s, clock_timestamp(), NULL, 'system', 'output_blocked', %s, 'success', "
                "%s)", (uuid4(), str(request_id), Jsonb({"stage": "output"})))
        return row[0]

    def abandon_generating(self, request_id: UUID, user_id: UUID, *,
                          stale_seconds: int) -> bool:
        """Закрывает зависший запрос после аварии: статус technical_error, ответ не выдаётся."""
        with self._db.transaction() as conn:
            row = conn.execute(
                "UPDATE messages SET decision = 'technical_error', "
                "finished_at = clock_timestamp() "
                "WHERE request_id = %s AND user_id = %s AND decision = 'generating' "
                "AND created_at < clock_timestamp() - make_interval(secs => %s) "
                "RETURNING request_id", (request_id, user_id, stale_seconds)).fetchone()
        return row is not None
