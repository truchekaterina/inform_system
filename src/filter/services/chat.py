"""Конвейер обращения: снимок -> допуск -> генерация -> фиксация."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from src.common.clock import utcnow
from src.common.errors import Conflict, DomainDenial, Unavailable
from src.common.logging import get_logger
from src.filter.adapters.model import TemplateModel
from src.filter.domain.admission import AdmissionDecision, PolicySnapshot, admit
from src.filter.domain.matcher import find_phrase
from src.filter.repositories.accounts import Account
from src.filter.repositories.snapshot import SnapshotError
from src.filter.repositories.turns import (
    DEFAULT_VISIBLE,
    ChatRepository,
    RefusalRecord,
    StoredMessage,
)
from src.filter.services.ratelimit import RateWindow

log = get_logger(__name__)
STALE_GENERATING_SECONDS = 300


@dataclass(frozen=True)
class Answer:
    text: str
    refused: bool = False
    reason_code: str | None = None
    created_at: datetime | None = None


class Model(Protocol):
    def generate(self, question: str, decision: AdmissionDecision) -> str: ...


class OutputBlocked(Exception):
    """Выходной контроль отклонил ответ модели."""


class ChatService:
    def __init__(self, repo: ChatRepository, model: Model | None = None,
                 limiter: RateWindow | None = None,
                 clock: Callable[[], datetime] = utcnow) -> None:
        self._repo = repo
        self._model = model or TemplateModel()
        self._limiter = limiter or RateWindow(clock=clock)
        self._clock = clock

    def ask(self, account: Account, request_id: UUID, question: str) -> Answer:
        self._limiter.hit(str(account.user_id))
        existing = self._repo.existing(request_id, account.user_id)
        if existing is not None:
            if existing.question.strip() != question.strip():
                raise Conflict("Идентификатор запроса уже использован с другим вопросом")
            return self._replay(existing)

        try:
            snapshot = self._repo.load(question)
        except SnapshotError as exc:
            log.error("snapshot_failed reason=%s", exc.reason)
            self._record(account, request_id, question, None,
                         DomainDenial("technical_error", "system"), topic_id=None)
            raise Unavailable("Проверка контекста недоступна") from None

        try:
            decision = admit(request_id, snapshot, self._clock())
        except DomainDenial as denial:
            created_at = self._record(account, request_id, question, snapshot.policy, denial,
                                      topic_id=snapshot.topic_id)
            return Answer(DEFAULT_VISIBLE, True, denial.reason_code, created_at)

        self._repo.mark_generating(decision, account.user_id, question)
        try:
            text = self._model.generate(question, decision)
            if not text.strip():
                raise OutputBlocked()
            policy = snapshot.policy
            if find_phrase(text, policy.phrases) is not None or \
                    find_phrase(text, policy.markers) is not None:
                raise OutputBlocked()
        except OutputBlocked:
            # Т-21: ответ модели не выдаётся; `technical_error` + аудит `output_blocked`,
            # предметная карточка L3/L4 (и задача доставки) не создаётся.
            created_at = self._repo.mark_output_blocked(request_id, account.user_id)
            if created_at is None:
                raise Unavailable("Обработка запроса прервана") from None
            return Answer(DEFAULT_VISIBLE, True, None, created_at)
        except Exception:  # noqa: BLE001 - наружу уходит только факт недоступности
            log.exception("generation_failed")
            denial = DomainDenial("technical_error", "system")
            try:
                self._record(account, request_id, question, snapshot.policy, denial,
                             topic_id=decision.topic_id)
            except Conflict:
                # Обращение уже закрыто отменой или истёкшим `generating`: ответа нет.
                raise Unavailable("Обработка запроса прервана") from None
            raise Unavailable("Генерация недоступна") from None

        created_at = self._repo.mark_answer(request_id, account.user_id, text)
        if created_at is None:
            # Запись отменена (истёк `generating`) или принадлежит другому обращению:
            # незафиксированный ответ не выдаётся.
            raise Unavailable("Обработка запроса прервана")
        return Answer(text, created_at=created_at)

    def _replay(self, message: StoredMessage) -> Answer:
        if message.decision == "pass" and message.visible_text:
            return Answer(message.visible_text, created_at=message.created_at)
        if message.decision == "refused":
            return Answer(message.visible_text or DEFAULT_VISIBLE, True, None,
                          message.created_at)
        if message.decision == "generating":
            if self._repo.abandon_generating(message.request_id, message.user_id,
                                             stale_seconds=STALE_GENERATING_SECONDS):
                raise Unavailable("Предыдущая обработка прервана")
            raise Conflict("Запрос ещё обрабатывается")
        raise Unavailable("Предыдущая обработка завершилась ошибкой")

    def _record(self, account: Account, request_id: UUID, question: str,
                policy: PolicySnapshot | None, denial: DomainDenial, *,
                topic_id: str | None) -> datetime | None:
        record = RefusalRecord(
            request_id=request_id, user_id=account.user_id, question=question,
            topic_id=topic_id, policy=policy,
            reason_code=denial.reason_code, phrase=denial.phrase, excerpt=denial.excerpt,
            evidence=tuple(denial.evidence))
        return self._repo.record_refusal(record)
