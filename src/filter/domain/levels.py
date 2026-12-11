"""Порог серии: подсчёт событий темы в скользящем окне (раздел 7, правило B)."""
from __future__ import annotations


class LevelRuleError(ValueError):
    pass


def validate_window(n: int, t_seconds: int) -> None:
    if not 2 <= n <= 100:
        raise LevelRuleError("invalid_n")
    if not 1 <= t_seconds <= 86400:
        raise LevelRuleError("invalid_t")


def level_for_count(count: int, n: int) -> str:
    """count включает текущее событие."""
    if count < 1:
        raise LevelRuleError("invalid_count")
    return "L4" if count >= n else "L3"


def is_burst(count: int, n: int) -> bool:
    return count >= n