"""Единая точка выбора локального кодировщика демонстрационной поставки.

Векторизация выполняется лексическим кодировщиком demo.py без моделей, ML-библиотек
и сети. Внешний RAG подключается через контракт Encoder, а не заменой доменных проверок.
"""
from __future__ import annotations

from math import isclose, isfinite
from typing import Protocol

from src.filter.adapters import demo

DIMENSIONS = demo.DIMENSIONS


class Encoder(Protocol):
    """Интерфейс локального кодировщика для индексации, поиска и допуска."""

    def offsets(self, text: str) -> list[tuple[int, int]]: ...

    def query(self, text: str) -> list[float]: ...

    def passages(self, texts: list[str]) -> list[list[float]]: ...


def identity() -> tuple[str, str]:
    """Идентификатор модели и ревизии, с которыми связаны векторы индекса."""
    return demo.MODEL, demo.REVISION


def threshold() -> float:
    """Порог сходства, при котором кандидат считается совпадением."""
    return demo.THRESHOLD


def validate(vector: list[float]) -> list[float]:
    """Отклоняет неверную размерность, нечисловые значения и нарушение единичной нормы."""
    if len(vector) != DIMENSIONS or not all(isfinite(x) for x in vector):
        raise ValueError("Некорректный вектор кодировщика")
    if not isclose(sum(x * x for x in vector), 1, abs_tol=1e-5):
        raise ValueError("Вектор кодировщика не нормирован")
    return vector


def local_model() -> Encoder:
    """Возвращает общий экземпляр кодировщика."""
    return demo.local_model()
