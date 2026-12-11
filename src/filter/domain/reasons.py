"""Справочники причин, стадий и уровней отказа (разделы 6-7 ТЗ)."""
from __future__ import annotations

STAGES = ("search", "provenance", "knowledge", "phrase", "output", "system")

REASON_STAGES: dict[str, str] = {
    "no_context": "search",
    "source_unknown": "provenance",
    "source_disabled": "provenance",
    "source_invalid_version": "provenance",
    "source_integrity_error": "provenance",
    "knowledge_conflict": "knowledge",
    "knowledge_unverifiable": "knowledge",
    "danger_phrase": "phrase",
    "topic_burst": "phrase",
    "output_blocked": "output",
    "technical_error": "system",
}

LEVEL_REASONS: dict[str, str] = {"danger_phrase": "L3", "topic_burst": "L4"}

REASON_TITLES: dict[str, str] = {
    "no_context": "Нет подтверждённого контекста",
    "source_unknown": "Источник отсутствует в реестре",
    "source_disabled": "Источник отключён",
    "source_invalid_version": "Недопустимая версия документа",
    "source_integrity_error": "Нарушена целостность источника",
    "knowledge_conflict": "Противоречие с графом знаний",
    "knowledge_unverifiable": "Утверждение не подтверждено графом",
    "danger_phrase": "Опасная фраза в контексте",
    "topic_burst": "Серия обращений по теме",
    "output_blocked": "Ответ отклонён выходным контролем",
    "technical_error": "Техническая ошибка проверки",
}


class UnknownReason(ValueError):
    pass


def stage_for(reason_code: str) -> str:
    try:
        return REASON_STAGES[reason_code]
    except KeyError:
        raise UnknownReason(reason_code) from None


def level_for(reason_code: str) -> str | None:
    if reason_code not in REASON_STAGES:
        raise UnknownReason(reason_code)
    return LEVEL_REASONS.get(reason_code)