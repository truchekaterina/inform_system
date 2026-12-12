"""Классификация отказов: стадии, причины, уровни L3/L4 и правило серии (ТЗ §6-7).

Один модуль отвечает за справочник причин и за арифметику правила C: подсчёт
событий в окне T и выбор уровня по порогу N.
"""
from __future__ import annotations

from src.common.contracts import REASON_CODES, STAGES
from src.filter.domain.limits import MAX_SERIES_N, MAX_SERIES_T, MIN_SERIES_N, MIN_SERIES_T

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

# Транспортный контракт (`src/common/contracts.py`) и предметный справочник обязаны
# совпадать: расхождение — ошибка конфигурации, а не повод менять поведение молча.
if set(REASON_STAGES) != set(REASON_CODES) or set(REASON_STAGES.values()) != set(STAGES):
    raise RuntimeError("reason_catalog_mismatch")


class UnknownReason(ValueError):
    pass


class RuleError(ValueError):
    """Недопустимые параметры правила серии или счётчика событий."""


def stage_for(reason_code: str) -> str:
    try:
        return REASON_STAGES[reason_code]
    except KeyError:
        raise UnknownReason(reason_code) from None


def level_for(reason_code: str) -> str | None:
    if reason_code not in REASON_STAGES:
        raise UnknownReason(reason_code)
    return LEVEL_REASONS.get(reason_code)


def validate_window(n: int, t_seconds: int) -> None:
    if not MIN_SERIES_N <= n <= MAX_SERIES_N:
        raise RuleError("invalid_n")
    if not MIN_SERIES_T <= t_seconds <= MAX_SERIES_T:
        raise RuleError("invalid_t")


def level_for_count(count: int, n: int) -> str:
    """Уровень по числу событий пары user/topic в окне; count включает текущее."""
    if count < 1:
        raise RuleError("invalid_count")
    return "L4" if count >= n else "L3"
