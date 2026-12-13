"""Явные прикладные исключения. Наружу не уходят SQL и трассировки."""
from __future__ import annotations


class AppError(Exception):
    """Общая форма прикладной ошибки, преобразуемой HTTP-слоем в ответ клиенту."""
    status_code = 500
    code = "internal_error"
    message = "Внутренняя ошибка"

    def __init__(self, message: str | None = None, *, detail: str | None = None) -> None:
        super().__init__(message or self.message)
        self.detail = detail


class Unauthorized(AppError):
    """Действующая сессия или подходящие учётные данные отсутствуют."""
    status_code = 401
    code = "unauthorized"
    message = "Требуется вход"


class Forbidden(AppError):
    """Запрос запрещён проверками доступа или политикой обработки данных."""
    status_code = 403
    code = "forbidden"
    message = "Доступ запрещён"


class NotFound(AppError):
    """Запись отсутствует либо недоступна в выборке текущего пользователя."""
    status_code = 404
    code = "not_found"
    message = "Объект не найден"


class Conflict(AppError):
    """Запрос противоречит уже зафиксированному состоянию записи."""
    status_code = 409
    code = "conflict"
    message = "Конфликт версии или карточки"


class ValidationFailed(AppError):
    """Входные данные не удовлетворяют требованиям операции."""
    status_code = 422
    code = "validation_error"
    message = "Некорректные данные"


class RateLimited(AppError):
    """Лимит попыток исчерпан. Дальнейшая обработка временно ограничена."""
    status_code = 429
    code = "rate_limited"
    message = "Слишком много запросов"


class Unavailable(AppError):
    """Обязательный компонент недоступен. Продолжать обработку запроса нельзя."""
    status_code = 503
    code = "dependency_unavailable"
    message = "Обязательная зависимость недоступна"


class DomainDenial(Exception):
    """Отказ предгенерационной проверки: причина и стадия фиксируются в событии."""

    def __init__(self, reason_code: str, stage: str, *, evidence: tuple[str, ...] = (),
                 phrase: str | None = None, excerpt: str | None = None,
                 topic_id: str | None = None) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code
        self.stage = stage
        self.evidence = evidence
        self.phrase = phrase
        self.excerpt = excerpt
        self.topic_id = topic_id


def error_body(code: str, message: str, trace_id: str) -> dict[str, object]:
    """Единый формат ошибки HTTP: `{"error": {"code", "message", "trace_id"}}`."""
    return {"error": {"code": code, "message": message, "trace_id": trace_id}}