"""Сценарий вопроса сотрудника в Filter.
Сервис связывает локальный поиск, доменный допуск и генерацию. Репозиторий
фиксирует состояние обращения, чтобы повтор запроса не вызывал модель заново.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import NoReturn, Protocol
from uuid import UUID, uuid4

from src.common.errors import Conflict, DomainDenial, Unavailable
from src.common.logging import get_logger
from src.filter.adapters.deepseek import GenerationError
from src.filter.adapters.e5 import local_model
from src.filter.adapters.model import TemplateModel
from src.filter.domain.admission import AdmissionDecision, admit
from src.filter.domain.external_transfer import ExternalTransferDenied, sensitive_input
from src.filter.domain.matcher import EmptyOutput, OutputBlocked, check_output, redact_markers
from src.filter.domain.policy import PolicySnapshot
from src.filter.domain.questions import search_text
from src.filter.domain.replies import (
    DEFAULT_VISIBLE,
    NEUTRAL_QUESTION,
    NO_CONTEXT,
    refusal_text,
)
from src.filter.repositories.accounts import Account
from src.filter.repositories.turns import ChatRepository, RefusalRecord, StoredMessage
from src.filter.services.ratelimit import RateWindow

log = get_logger(__name__)
STALE_GENERATING_SECONDS = 300


@dataclass(frozen=True)
class Answer:
    """Ответ сотруднику: нейтральный текст и время фиксации.

    Внутренняя причина отказа сотруднику не выдаётся, поэтому в ответе её нет.
    """

    text: str
    created_at: datetime | None = None

    @property
    def refused(self) -> bool:
        return self.text in (DEFAULT_VISIBLE, NO_CONTEXT)


def generation_evidence(exc: Exception) -> tuple[str, ...]:
    # Не записываем исключения провайдера, тело ответа или параметры запроса.
    if isinstance(exc, GenerationError) and exc.args in (
        ("provider_error",), ("invalid_choices",), ("incomplete_answer",), ("generation_failed",)
    ):
        return exc.args
    return ("generation_failed",)


class Model(Protocol):
    """Получает решение о допуске. Проверку результата выполняет вызывающий сервис."""
    def generate(self, decision: AdmissionDecision) -> str: ...


class ChatService:
    """Управляет обработкой обращения от проверки повтора до сохранения ответа или отказа."""
    def __init__(self, repo: ChatRepository, model: Model | None = None,
                 limiter: RateWindow | None = None,
                 clock: Callable[[], datetime] | None = None) -> None:
        self._repo = repo
        self._model = model or TemplateModel()
        self._limiter = limiter or RateWindow(clock=clock)

    def submit(self, account: Account, key: UUID | None, question: str) -> tuple[UUID, Answer]:
        """Номер назначает сервер. Повтор ключа допускает только чтение результата."""
        request_id = uuid4()
        self._limiter.hit(str(account.user_id))
        if key is not None:
            reserved = self._repo.reserve(account.user_id, key, request_id, question)
            if reserved != request_id:
                self._expire(reserved, account.user_id)
                message = self._repo.existing(reserved, account.user_id)
                if message is None:
                    raise Conflict("Результат пока не подтверждён")
                return reserved, self._replay(message, question)
        return request_id, self._process(account, request_id, question)

    def operation(self, account: Account, key: UUID) -> UUID | None:
        request_id = self._repo.operation(account.user_id, key)
        if request_id:
            self._expire(request_id, account.user_id)
        return request_id

    def _expire(self, request_id: UUID, user_id: UUID) -> None:
        """Повтор и опрос статуса завершают зависшую операцию без запуска модели."""
        self._repo.abandon_generating(request_id, user_id, stale_seconds=STALE_GENERATING_SECONDS)

    def ask(self, account: Account, request_id: UUID, question: str) -> Answer:
        """Обрабатывает вопрос с идентификатором повторной отправки.
        Предметный отказ даёт нейтральное сообщение после регистрации события.
        Сбой обязательной проверки прерывает обработку, даже если генератор доступен.
        """
        self._limiter.hit(str(account.user_id))

        return self._process(account, request_id, question)

    def _process(self, account: Account, request_id: UUID, question: str) -> Answer:
        existing = self._repo.existing(request_id, account.user_id)
        if existing is not None:
            return self._replay(existing, question)

        try:
            # Вычисляем вектор до открытия транзакции. При сбое поиск по словам
            # не подменяет семантический поиск.
            embedder = local_model()
            query = embedder.query(search_text(question))
            snapshot = self._repo.load(query)
        except Exception as exc:  # noqa: BLE001 - граница адаптера, без текста и параметров SQL
            log.error("snapshot_failed type=%s", type(exc).__name__)
            # Политики нет: в карточку не попадает потенциально чувствительный текст.
            self._technical(account, request_id, NEUTRAL_QUESTION, None, topic_id=None,
                            message="Проверка контекста недоступна")

        policy = snapshot.policy
        # В историю передаём маскированный вопрос. Для допуска нужен исходный
        # текст, иначе проверка внешней передачи не увидит чувствительные маркеры.
        sensitive = sensitive_input(question)
        safe_question = "[СКРЫТО]" if sensitive else policy.redact(question)
        try:
            decision = admit(request_id, snapshot, embedder.offsets, question=question)
        except DomainDenial as denial:
            if denial.reason_code == "technical_error":
                self._technical(account, request_id, safe_question, policy,
                                topic_id=snapshot.topic_id, message="Проверка контекста недоступна")
            # Пустая выдача не должна скрывать нарушение в самом вопросе.
            if sensitive and denial.reason_code == "no_context":
                return self._sensitive(account, request_id, question, policy, snapshot.topic_id)
            created_at = self._record(account, request_id, safe_question, policy, denial,
                                      topic_id=denial.topic_id or snapshot.topic_id, original=question)
            return Answer(refusal_text(denial.reason_code), created_at)
        except Exception as exc:  # noqa: BLE001 - ошибка токенизатора или проверки
            log.error("admission_failed type=%s", type(exc).__name__)
            self._technical(account, request_id, safe_question, policy,
                            topic_id=snapshot.topic_id, message="Проверка контекста недоступна")

        if sensitive:
            return self._sensitive(account, request_id, question, policy, decision.topic_id)

        # Сначала фиксируем допуск и ссылки на снимок. Вызов модели идёт уже
        # вне транзакции, а незавершённое обращение можно обнаружить при запуске.
        self._repo.mark_generating(decision, account.user_id, safe_question)
        if not self._repo.can_generate(decision, account.user_id):
            raise Unavailable("Обработка запроса прервана")
        try:
            # Результат даже доверенного адаптера нельзя показывать до выходной проверки.
            text = self._model.generate(decision)
            check_output(text, policy)
        except ExternalTransferDenied as exc:
            # Маркер только в документе не является нарушением сотрудника.
            evidence = (exc.cause,)
            if exc.cause in {"context_mismatch", "transfer_unavailable"}:
                self._technical(account, request_id, safe_question, policy, topic_id=decision.topic_id,
                                message="Проверка передачи недоступна", evidence=evidence)
            if exc.cause == "sensitive_input" or (
                    exc.cause == "sensitive_marker" and policy.redact(question) != question):
                denial = DomainDenial("transfer_sensitive", "transfer", evidence=evidence,
                                      phrase="Чувствительные данные", excerpt="[Скрыто]")
            else:
                denial = DomainDenial("transfer_denied", "transfer", evidence=evidence)
            created_at = self._record(account, request_id, safe_question, policy, denial,
                                      topic_id=decision.topic_id)
            return Answer(DEFAULT_VISIBLE, created_at)
        except EmptyOutput:
            self._technical(account, request_id, safe_question, policy,
                            topic_id=decision.topic_id, message="Модель вернула пустой ответ", evidence=("empty_answer",))
        except OutputBlocked as exc:
            # Запрещённый ответ модели не сохраняется: пишется предметный отказ.
            created_at = self._record(account, request_id, safe_question, policy,
                                      DomainDenial("output_blocked", "output", evidence=exc.evidence),
                                      topic_id=decision.topic_id)
            return Answer(DEFAULT_VISIBLE, created_at)
        except Exception as exc:  # noqa: BLE001 - наружу уходит только факт недоступности
            log.error("generation_failed type=%s request_id=%s", type(exc).__name__, request_id)
            self._technical(account, request_id, safe_question, policy,
                            topic_id=decision.topic_id, message="Генерация недоступна", evidence=generation_evidence(exc))

        created_at = self._repo.mark_answer(decision, account.user_id, text)
        if created_at is None:
            # Запись отменена (истёк `generating`) или принадлежит другому обращению:
            # незафиксированный ответ не выдаётся.
            raise Unavailable("Обработка запроса прервана")
        return Answer(text, created_at)

    def _replay(self, message: StoredMessage, question: str) -> Answer:
        """Повторный запрос не вызывает модель и возвращает тот же нейтральный ответ."""
        if message.decision != "technical_error":
            safe_question = ("[СКРЫТО]" if sensitive_input(question)
                             else redact_markers(question, message.markers))
            if message.question.strip() != safe_question.strip():
                raise Conflict("Идентификатор запроса уже использован с другим вопросом")
        if message.decision in ("pass", "refused"):
            return Answer(message.visible_text or DEFAULT_VISIBLE, message.created_at)
        if message.decision == "generating":
            if self._repo.abandon_generating(message.request_id, message.user_id,
                                             stale_seconds=STALE_GENERATING_SECONDS):
                raise Unavailable("Предыдущая обработка прервана")
            raise Conflict("Запрос ещё обрабатывается")
        raise Unavailable("Предыдущая обработка завершилась ошибкой")

    def _sensitive(self, account: Account, request_id: UUID, question: str,
                   policy: PolicySnapshot, topic: str) -> Answer:
        """Применяем защиту входа и в автономном режиме, до отправки модели."""
        denial = DomainDenial("transfer_sensitive", "transfer", evidence=("sensitive_input",),
                              phrase="Чувствительные данные", excerpt="[Скрыто]")
        created = self._record(account, request_id, "[СКРЫТО]", policy, denial, topic_id=topic,
                               original=question)
        return Answer(DEFAULT_VISIBLE, created)

    def _technical(self, account: Account, request_id: UUID, question: str,
                   policy: PolicySnapshot | None, *, topic_id: str | None,
                   message: str, evidence: tuple[str, ...] = ()) -> NoReturn:
        """Техническая ошибка: карточка `technical_error`, затем 503 без текста модели."""
        denial = DomainDenial("technical_error", "system", evidence=evidence)
        try:
            self._record(account, request_id, question, policy, denial, topic_id=topic_id)
        except Conflict:
            raise Unavailable("Обработка запроса прервана") from None
        raise Unavailable(message)

    def _record(self, account: Account, request_id: UUID, question: str,
                policy: PolicySnapshot | None, denial: DomainDenial, *,
                topic_id: str | None, original: str | None = None) -> datetime:
        """Единый механизм регистрации предметного отказа."""
        record = RefusalRecord(
            request_id=request_id, user_id=account.user_id, question=question,
            topic_id=topic_id, policy=policy,
            reason_code=denial.reason_code, phrase=denial.phrase, excerpt=denial.excerpt,
            evidence=tuple(denial.evidence), original=original)
        return self._repo.record_refusal(record)

    def recover_interrupted(self) -> int:
        """Восстановление при старте: закрывает незавершённые сообщения прошлого запуска."""
        return self._repo.recover_interrupted_messages()



