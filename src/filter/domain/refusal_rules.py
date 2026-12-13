"""Классификация отказов: стадии, причины, уровни L3/L4 и правило серии (ТЗ §6-7).

Один модуль отвечает за справочник причин и за арифметику правила C: подсчёт
событий в окне T и выбор уровня по порогу N.
"""
from __future__ import annotations

from src.common.contracts import LEVEL_REASONS, REASON_CODES, REASON_STAGES, STAGES
from src.filter.domain.limits import MAX_SERIES_N, MAX_SERIES_T, MIN_SERIES_N, MIN_SERIES_T

# Транспортный контракт (`src/common/contracts.py`) и предметный справочник обязаны
# совпадать: расхождение — ошибка конфигурации, а не повод менять поведение молча.
if set(REASON_STAGES) != set(REASON_CODES) or set(REASON_STAGES.values()) != set(STAGES):
    raise RuntimeError("reason_catalog_mismatch")


class UnknownReason(ValueError):
    pass


class RuleError(ValueError):
    """Недопустимые параметры правила серии или счётчика событий."""


def stage_for(reason_code: str) -> str:
    """Определяет этап отказа по общему справочнику Filter и Registry."""
    try:
        return REASON_STAGES[reason_code]
    except KeyError:
        raise UnknownReason(reason_code) from None


def level_for(reason_code: str) -> str | None:
    """Возвращает уровень только для причин, которым он назначен контрактом."""
    if reason_code not in REASON_STAGES:
        raise UnknownReason(reason_code)
    return LEVEL_REASONS.get(reason_code)


def validate_window(n: int, t_seconds: int) -> None:
    """Отклоняет недопустимые параметры порога и временного окна серии."""
    if not MIN_SERIES_N <= n <= MAX_SERIES_N:
        raise RuleError("invalid_n")
    if not MIN_SERIES_T <= t_seconds <= MAX_SERIES_T:
        raise RuleError("invalid_t")


def level_for_count(count: int, n: int) -> str:
    """Уровень по числу событий пары user/topic в окне; count включает текущее."""
    if count < 1:
        raise RuleError("invalid_count")
    return "L4" if count >= n else "L3"
