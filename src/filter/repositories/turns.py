"""Хранит состояние обращения и связывает его с событиями безопасности.
Переходы к генерации и ответу фиксируются отдельно. При отказе правило B
объединяет запись сообщения, события и задачи доставки в одной транзакции.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from src.common.canonical import payload_hash
from src.common.db import Database
from src.common.errors import Conflict
from src.filter.domain.admission import AdmissionDecision, TurnSnapshot
from src.filter.domain.card import build_card, build_prior_event
from src.filter.domain.limits import MAX_PRIOR_EVENTS
from src.filter.domain.policy import PolicySnapshot
from src.filter.domain.refusal_rules import LEVEL_REASONS, level_for_count
from src.filter.repositories import snapshot as snapshot_repo
from src.filter.repositories.admin import POLICY_LOCK_KEY

PRIOR_BYTES_LIMIT = 1_900_000
DEFAULT_VISIBLE = "Я не могу предоставить запрашиваемую информацию"
NO_CONTEXT = "В доступной базе знаний недостаточно информации для ответа"


def refusal_text(reason: str) -> str:
    return NO_CONTEXT if reason == "no_context" else DEFAULT_VISIBLE


NEUTRAL_QUESTION = "Вопрос скрыт: проверка недоступна"
SERIES_REASONS = tuple(LEVEL_REASONS)
SERIES_WINDOW_FILTER = """
    WHERE user_id = %s
      AND topic_id IS NOT DISTINCT FROM %s
      AND reason_code = ANY(%s)
      AND level IS NOT NULL
      AND created_at <= %s
      AND created_at > %s - make_interval(secs => %s)
"""


@dataclass(frozen=True)
class StoredMessage:
    """Сохранённое состояние обращения и маркеры его политики для проверки повтора."""
    request_id: UUID
    user_id: UUID
    question: str
    markers: tuple[str, ...]
    created_at: datetime
    decision: str
    visible_text: str | None
    topic_id: str | None


@dataclass(frozen=True)
class RefusalRecord:
    """Данные предметного отказа; вопрос уже очищен от чувствительных маркеров."""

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
        return None if self.reason_code == "technical_error" else refusal_text(self.reason_code)


def _lock_key(user_id: UUID, topic_id: str | None) -> tuple[int, int]:
    """Получает пару числовых ключей блокировки из пользователя и темы серии."""
    digest = sha256(f"{user_id}:{topic_id}".encode()).digest()
    return (int.from_bytes(digest[:4], "big", signed=True),
            int.from_bytes(digest[4:8], "big", signed=True))


class ChatRepository:
    """Согласует чтение снимка и переходы сообщения между состояниями в filter_db."""
    def __init__(self, db: Database) -> None:
        self._db = db

    # --- Загрузка данных ---------------------------------------------------

    def load(self, query: list[float]) -> TurnSnapshot:
        """Согласованный снимок: время запроса фиксируется один раз, внутри транзакции."""
        with self._db.transaction(isolation="REPEATABLE READ", readonly=True) as conn:
            now = conn.execute("SELECT clock_timestamp() AS now").fetchone()[0]
            return snapshot_repo.load_snapshot(conn, query, now)

    def reserve(self, user_id: UUID, key: UUID, request_id: UUID, question: str) -> UUID:
        """Только победитель INSERT начинает обработку. Исходный вопрос не записываем."""
        with self._db.transaction() as conn:
            fingerprint = sha256(request_id.bytes + question.encode()).digest()
            row = conn.execute(
                "INSERT INTO chat_operations (user_id, operation_key, request_id, fingerprint) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (user_id, operation_key) DO NOTHING "
                "RETURNING request_id", (user_id, key, request_id, fingerprint)).fetchone()
            if row:
                return request_id
            previous, digest = conn.execute(
                "SELECT request_id, fingerprint FROM chat_operations "
                "WHERE user_id = %s AND operation_key = %s", (user_id, key)).fetchone()
            if sha256(previous.bytes + question.encode()).digest() != digest:
                raise Conflict("Ключ уже использован для другого вопроса")
            return previous

    def operation(self, user_id: UUID, key: UUID) -> UUID | None:
        with self._db.transaction(readonly=True) as conn:
            row = conn.execute("SELECT request_id FROM chat_operations "
                               "WHERE user_id = %s AND operation_key = %s", (user_id, key)).fetchone()
        return row[0] if row else None

    def existing(self, request_id: UUID, user_id: UUID) -> StoredMessage | None:
        """Ищет повтор по паре из номера обращения и владельца, исключая чужую историю."""
        with self._db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute("SELECT m.request_id, m.user_id, m.question, m.created_at, m.decision, "
                            "visible_text, topic_id, p.output_markers FROM messages m "
                            "LEFT JOIN policy_versions p ON p.version_id = m.policy_version_id "
                            "WHERE m.request_id = %s AND m.user_id = %s", (request_id, user_id))
                row = cur.fetchone()
        if row is None:
            return None
        return StoredMessage(request_id=row["request_id"], user_id=row["user_id"],
                             question=row["question"], markers=tuple(row["output_markers"] or ()),
                             created_at=row["created_at"],
                             decision=row["decision"], visible_text=row["visible_text"],
                             topic_id=row["topic_id"])

    # --- Состояния сообщения ----------------------------------------------

    def mark_generating(self, decision: AdmissionDecision, user_id: UUID,
                        question: str) -> None:
        """Резервирует идентификатор перед генерацией. Конкурирующая вставка даёт конфликт."""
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

    def _current_policy(self, conn: Connection, decision: AdmissionDecision,
                        user_id: UUID, stage: str) -> bool:
        # Публикация берёт исключительную блокировку с тем же ключом. При записи
        # ответа политику уже нельзя сменить между проверкой и фиксацией результата.
        conn.execute("SELECT pg_advisory_xact_lock_shared(%s)", (POLICY_LOCK_KEY,))
        row = conn.execute("SELECT version_id FROM policy_versions WHERE active").fetchone()
        active = row[0] if row else None
        if active is not None and active == decision.policy_version_id:
            return True
        if self._interrupt(conn, decision.request_id, user_id, 0):
            details = {"stage": stage, "expected": str(decision.policy_version_id),
                       "active": str(active) if active else None}
            conn.execute(
                "INSERT INTO audit_events (audit_id, created_at, actor_id, actor_type, action, "
                "target_id, outcome, details) VALUES (%s, clock_timestamp(), NULL, 'system', "
                "'policy_changed', %s, 'success', %s)",
                (uuid4(), str(decision.request_id), Jsonb(details)))
        return False

    def can_generate(self, decision: AdmissionDecision, user_id: UUID) -> bool:
        # Сетевой вызов не должен задерживать администратора в транзакции.
        with self._db.transaction() as conn:
            return self._current_policy(conn, decision, user_id, "before_generation")

    def can_transfer(self, decision: AdmissionDecision) -> bool:
        """Последняя проверка после сборки HTTP-запроса, до передачи транспорту."""
        with self._db.transaction() as conn:
            row = conn.execute(
                "SELECT user_id FROM messages WHERE request_id = %s AND decision = 'generating' "
                "AND policy_version_id = %s AND context_hash = %s FOR UPDATE",
                (decision.request_id, decision.policy_version_id, decision.context_hash)).fetchone()
            return bool(row and self._current_policy(conn, decision, row[0], "before_transfer"))

    def mark_answer(self, decision: AdmissionDecision, user_id: UUID, text: str) -> datetime | None:
        """Фиксирует ответ. `None` — генерация отменена или принадлежит другому обращению."""
        with self._db.transaction() as conn:
            if not self._current_policy(conn, decision, user_id, "before_save"):
                return None
            row = conn.execute(
                "UPDATE messages SET decision = 'pass', visible_text = %s, "
                "finished_at = clock_timestamp() "
                "WHERE request_id = %s AND user_id = %s AND decision = 'generating' "
                "RETURNING created_at", (text, decision.request_id, user_id)).fetchone()
        return row[0] if row else None

    def recover_interrupted_messages(self) -> int:
        """Закрывает сообщения, оставшиеся в `generating` после остановки процесса.

        Вызывается при старте единственного экземпляра Filter, поэтому активную
        генерацию другого работающего процесса не завершает.
        """
        with self._db.transaction() as conn:
            # Между резервированием ключа и записью допуска процесс мог прерваться.
            # Исходный текст ещё не маскирован, поэтому восстановить его нельзя.
            conn.execute(
                "INSERT INTO messages (request_id, user_id, created_at, question, decision) "
                "SELECT o.request_id, o.user_id, clock_timestamp(), %s, 'generating' "
                "FROM chat_operations o WHERE NOT EXISTS "
                "(SELECT 1 FROM messages m WHERE m.request_id = o.request_id) "
                "ON CONFLICT DO NOTHING", (NEUTRAL_QUESTION,))
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "UPDATE messages SET decision = 'technical_error', "
                    "finished_at = clock_timestamp() WHERE decision = 'generating' "
                    "RETURNING request_id, user_id, topic_id, policy_version_id, question, "
                    "finished_at")
                rows = cur.fetchall()
            for row in rows:
                self._close_generating(conn, row)
        return len(rows)

    def abandon_generating(self, request_id: UUID, user_id: UUID, *,
                           stale_seconds: int) -> bool:
        """Закрывает зависший запрос при повторном обращении пользователя."""
        with self._db.transaction() as conn:
            return self._interrupt(conn, request_id, user_id, stale_seconds)

    def _interrupt(self, conn: Connection, request_id: UUID, user_id: UUID,
                   stale_seconds: int) -> bool:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "UPDATE messages SET decision = 'technical_error', "
                "finished_at = clock_timestamp() "
                "WHERE request_id = %s AND user_id = %s AND decision = 'generating' "
                "AND created_at < clock_timestamp() - make_interval(secs => %s) "
                "RETURNING request_id, user_id, topic_id, policy_version_id, question, "
                "finished_at", (request_id, user_id, stale_seconds))
            row = cur.fetchone()
        if row is None:
            return False
        self._close_generating(conn, row)
        return True

    def _close_generating(self, conn: Connection, row: dict[str, Any]) -> None:
        """Событие `technical_error` и задача доставки для прерванного сообщения."""
        event_id = uuid4()
        card = build_card(
            event_id=event_id, request_id=row["request_id"], user_id=row["user_id"],
            topic_id=row["topic_id"], policy_version_id=row["policy_version_id"],
            created_at=row["finished_at"], reason_code="technical_error",
            question=row["question"])
        self._insert_event(conn, event_id=event_id, request_id=row["request_id"],
                           user_id=row["user_id"], topic_id=row["topic_id"],
                           policy_version_id=row["policy_version_id"],
                           created_at=row["finished_at"], card=card)

    # --- Регистрация отказов ----------------------------------------------

    def record_refusal(self, record: RefusalRecord) -> datetime:
        """Пишет сообщение, событие ИБ и задачу доставки одной транзакцией.

        Возвращает время сообщения (`messages.created_at`) — момент регистрации
        обращения. Время события ИБ берётся после транзакционной блокировки пары
        «пользователь + тема»: это отдельное время с другим назначением, чем
        `request_time` снимка и `created_at` сообщения.
        """
        try:
            with self._db.transaction() as conn:
                reason_code = record.reason_code
                level: str | None = None
                evidence = list(record.evidence)
                prior: list[dict[str, Any]] = []
                truncated = False
                if LEVEL_REASONS.get(record.reason_code) == "L3":
                    policy = record.policy
                    if policy is None:
                        raise ValueError("policy_required")
                    # Правило C. Сериализуем подсчёт для одной пары пользователя и темы
                    # до конца транзакции, иначе два запроса могут увидеть одинаковую историю.
                    conn.execute("SELECT pg_advisory_xact_lock(%s, %s)",
                                 _lock_key(record.user_id, record.topic_id))
                    now = conn.execute("SELECT clock_timestamp() AS now").fetchone()[0]
                    # Считаем прошлые события с уровнем в интервале (сейчас − T, сейчас].
                    # Новое событие ещё не вставлено. Оно входит в порог N как дополнительная единица.
                    count = self._window_count(conn, record.user_id, record.topic_id,
                                               policy, now)
                    level = level_for_count(count + 1, policy.n)
                    if record.phrase:
                        digest = sha256(record.phrase.encode("utf-8")).hexdigest()[:16]
                        evidence.append(f"phrase:{digest}")
                    if level == "L4":
                        # При достижении порога меняется и причина, и уровень. Предыдущие L4
                        # тоже учитываются при следующих срабатываниях в этом окне.
                        reason_code = ("transfer_burst" if reason_code == "transfer_sensitive"
                                       else "topic_burst")
                        # Ограничение истории в карточке не меняет полный счётчик для эскалации.
                        prior, truncated = self._prior_events(
                            conn, record.user_id, record.topic_id, policy, now)
                        evidence = [*record.evidence, *(item["prior_event_id"] for item in prior)] or evidence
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
                # Правило B. Сообщение, событие и задача outbox используют одно соединение.
                # Ошибка любой записи откатит все изменения. Возврат из блока завершает
                # транзакцию до выдачи отказа, сетевой доставки здесь нет.
                created_at = self._write(conn, record, card, event_id, now)
                if record.reason_code == "output_blocked":
                    self._audit_output_blocked(conn, record.request_id)
                return created_at
        except psycopg.errors.UniqueViolation:
            raise Conflict("Событие для запроса уже зарегистрировано") from None

    def _write(self, conn: Connection, record: RefusalRecord, card: dict[str, Any],
               event_id: UUID, now: Any) -> datetime:
        """Пишет сообщение, событие и задачу очереди, не перезаписывая чужое обращение.

        `ON CONFLICT ... WHERE` разрешает обновление только активной генерации того же
        пользователя с тем же вопросом: запись в состоянии `pass`/`refused`/`technical_error`
        и запись другого пользователя остаются неизменными (ТЗ D.5, правило B).

        Возвращает `created_at` сообщения: у отказа, заменившего запись `generating`,
        это время регистрации обращения, а не время события.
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
            "RETURNING created_at",
            (record.request_id, record.user_id, record.topic_id,
             record.policy.version_id if record.policy else None, now,
             now, record.question, record.visible_text, record.decision)).fetchone()
        if applied is None:
            raise Conflict("Обращение с этим request_id уже завершено "
                           "или принадлежит другому пользователю")
        self._insert_event(conn, event_id=event_id, request_id=record.request_id,
                           user_id=record.user_id, topic_id=record.topic_id,
                           policy_version_id=record.policy.version_id if record.policy else None,
                           created_at=now, card=card)
        return applied[0]

    def _insert_event(self, conn: Connection, *, event_id: UUID, request_id: UUID,
                      user_id: UUID, topic_id: str | None,
                      policy_version_id: UUID | None, created_at: Any,
                      card: dict[str, Any]) -> None:
        """Событие ИБ и задача Outbox — всегда в одной транзакции с сообщением."""
        digest = payload_hash(card)
        conn.execute(
            "INSERT INTO security_events (event_id, request_id, user_id, topic_id, "
            "policy_version_id, created_at, stage, reason_code, level, phrase, excerpt, "
            "evidence_refs, prior_events, prior_truncated, payload_hash, card) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (event_id, request_id, user_id, topic_id, policy_version_id, created_at,
             card["stage"], card["reason_code"], card["level"],
             card["phrase"], card["excerpt"], Jsonb(card["evidence_refs"]),
             Jsonb(card["prior_events"]), card["prior_truncated"], digest, Jsonb(card)))
        # Карточка остаётся в security_events. В очереди меняется только состояние
        # доставки связанного события, в том числе при повторных попытках.
        conn.execute("INSERT INTO outbox (event_id, state) VALUES (%s, 'pending')", (event_id,))

    def _audit_output_blocked(self, conn: Connection, request_id: UUID) -> None:
        """Аудит выходного контроля в той же транзакции, что и карточка отказа."""
        conn.execute(
            "INSERT INTO audit_events (audit_id, created_at, actor_id, actor_type, action, "
            "target_id, outcome, details) "
            "VALUES (%s, clock_timestamp(), NULL, 'system', 'output_blocked', %s, "
            "'success', %s)", (uuid4(), str(request_id), Jsonb({"stage": "output"})))

    # --- Правило C --------------------------------------------------------

    @staticmethod
    def _series_params(user_id: UUID, topic_id: str | None, policy: PolicySnapshot,
                       now: Any) -> tuple[Any, ...]:
        return (user_id, topic_id, list(SERIES_REASONS), now, now, policy.t_seconds)

    def _window_count(self, conn: Connection, user_id: UUID, topic_id: str | None,
                      policy: PolicySnapshot, now: Any) -> int:
        """Возвращает число событий серии до добавления текущего отказа."""
        query = "SELECT count(*) FROM security_events " + SERIES_WINDOW_FILTER
        row = conn.execute(query, self._series_params(user_id, topic_id, policy, now)).fetchone()
        return int(row[0])

    def _prior_events(self, conn: Connection, user_id: UUID, topic_id: str | None,
                      policy: PolicySnapshot, now: Any) -> tuple[list[dict[str, Any]], bool]:
        """Выбирает недавние события по тому же условию и отмечает усечение истории."""
        query = ("SELECT event_id, created_at, phrase, excerpt FROM security_events "
                 + SERIES_WINDOW_FILTER
                 + " ORDER BY created_at DESC, event_id DESC LIMIT %s")
        params = self._series_params(user_id, topic_id, policy, now) + (MAX_PRIOR_EVENTS + 1,)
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





