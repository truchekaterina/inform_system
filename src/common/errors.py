"""Явные прикладные исключения. Наружу не уходят SQL и трассировки."""
from __future__ import annotations


class AppError(Exception):
    status_code = 500
    code = "internal_error"
    message = "Внутренняя ошибка"

    def __init__(self, message: str | None = None, *, detail: str | None = None) -> None:
        super().__init__(message or self.message)
        self.detail = detail


class PayloadTooLarge(AppError):
    status_code = 413
    code = "payload_too_large"
    message = "Размер запроса превышен"


class Unauthorized(AppError):
    status_code = 401
    code = "unauthorized"
    message = "Требуется вход"


class Forbidden(AppError):
    status_code = 403
    code = "forbidden"
    message = "Доступ запрещён"


class NotFound(AppError):
    status_code = 404
    code = "not_found"
    message = "Объект не найден"


class Conflict(AppError):
    status_code = 409
    code = "conflict"
    message = "Конфликт версии или карточки"


class ValidationFailed(AppError):
    status_code = 422
    code = "validation_error"
    message = "Некорректные данные"


class RateLimited(AppError):
    status_code = 429
    code = "rate_limited"
    message = "Слишком много запросов"


class Unavailable(AppError):
    status_code = 503
    code = "dependency_unavailable"
    message = "Обязательная зависимость недоступна"


class DomainDenial(Exception):
    """Отказ предгенерационной проверки: причина и стадия фиксируются в событии."""

    def __init__(self, reason_code: str, stage: str, *, evidence: tuple[str, ...] = (),
                 phrase: str | None = None, excerpt: str | None = None) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code
        self.stage = stage
        self.evidence = evidence
        self.phrase = phrase
        self.excerpt = excerpt