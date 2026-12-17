"""Детерминированная модель-заглушка: ответ строится только из доверенного контекста.

В демонстрационной поставке языковая модель не используется: текст ответа
собирается из прошедшего допуск контекста и явно помечается как демонстрационный.
"""
from __future__ import annotations

from src.filter.domain.admission import AdmissionDecision
from src.filter.domain.limits import MAX_ANSWER_CHARS
from src.filter.domain.questions import direct_answer, focused_parts


class GenerationError(Exception):
    """Безопасный код сбоя внешнего генератора без текста ответа и параметров запроса."""


class TemplateModel:
    """Подменяемая реализация генератора (интерфейс Model)."""

    def __init__(self,
                 prefix: str = "Демонстрационный ответ (языковая модель не используется): ",
                 limit: int = MAX_ANSWER_CHARS) -> None:
        if limit < 1:
            raise ValueError("invalid_limit")
        self._prefix = prefix
        self._limit = limit

    def generate(self, decision: AdmissionDecision) -> str:
        """Ответ строится только из доверенного контекста, включённого в допуск."""
        answer = direct_answer(decision)
        if answer:
            return (self._prefix + answer)[:self._limit]
        context = "\n".join(focused_parts(decision)) or decision.context_text
        lines = [line.strip() for line in context.splitlines() if line.strip()]
        body = " ".join(lines)
        if not body:
            return ""
        return (self._prefix + body)[: self._limit]
