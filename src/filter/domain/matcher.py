"""Нормализация текста, поиск фраз и маскирование: единственная реализация.

`folded()` — общая нормализация (NFC + `casefold()`). Нормализация меняет длину
строки, поэтому сопоставление выполняется по карте графемных кластеров, а результат
всегда возвращается в координатах исходного текста. Тот же механизм используется для
поиска опасных фраз, для маскирования маркеров и для безопасного фрагмента.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol
from unicodedata import normalize

import regex

from src.filter.domain.limits import (
    MAX_ANSWER_CHARS,
    MAX_CONTEXT_BYTES,
    MAX_EXCERPT_LENGTH,
    MAX_PHRASE_LENGTH,
    MAX_PHRASES,
)

REDACTION = "[СКРЫТО]"
EXCERPT_PADDING = 24


def folded(text: str) -> str:
    """Приводит строку к форме, используемой при сопоставлении выражений."""
    return normalize("NFC", text).casefold()


@dataclass(frozen=True)
class Match:
    """Хранит индекс правила и координаты совпадения для извлечения выдержки."""
    rule_index: int
    start: int
    end: int


class OutputBlocked(Exception):
    """Выходной контроль отклонил ответ модели: опасная фраза или маркер."""

    def __init__(self, reason: str = "output_invalid"):
        super().__init__()
        self.evidence = (reason,) if reason in {
            "output_length", "output_invalid", "output_phrase", "output_marker", "output_internal"
        } else ("output_invalid",)


class EmptyOutput(Exception):
    """Модель вернула пустой ответ: это техническая ошибка, а не отказ."""


class _Policy(Protocol):
    phrases: tuple[str, ...]
    markers: tuple[str, ...]


def folded_with_offsets(text: str) -> tuple[str, list[tuple[int, int]]]:
    """Нормализованный текст и координаты исходного текста для каждого его символа."""
    pieces: list[str] = []
    offsets: list[tuple[int, int]] = []
    for cluster in regex.finditer(r"\X", text):
        piece = folded(cluster.group())
        pieces.append(piece)
        offsets.extend([cluster.span()] * len(piece))
    return "".join(pieces), offsets


def _check_items(items: tuple[str, ...]) -> None:
    if not 1 <= len(items) <= MAX_PHRASES:
        raise ValueError("invalid_policy")
    for item in items:
        if not item.strip() or len(item) > MAX_PHRASE_LENGTH:
            raise ValueError("invalid_phrase")


def find_all_matches(text: str, phrases: tuple[str, ...]) -> tuple[Match, ...]:
    """Все буквальные совпадения фраз; координаты указывают в исходный текст."""
    if len(text.encode("utf-8")) > MAX_CONTEXT_BYTES:
        raise ValueError("context_size")
    _check_items(phrases)
    haystack, offsets = folded_with_offsets(text)
    matches: list[Match] = []
    for index, phrase in enumerate(phrases):
        needle = folded(phrase)
        if not needle:
            continue
        position = haystack.find(needle)
        while position >= 0:
            start = offsets[position][0]
            end = offsets[position + len(needle) - 1][1]
            matches.append(Match(index, start, end))
            position = haystack.find(needle, position + 1)
    return tuple(matches)


def find_phrase(text: str, phrases: tuple[str, ...]) -> Match | None:
    """Самое длинное совпадение, затем самое раннее, затем порядок фраз в политике."""
    matches = find_all_matches(text, phrases)
    if not matches:
        return None
    return min(matches, key=lambda item: (-len(folded(phrases[item.rule_index])),
                                          item.start, item.rule_index))


def _merged(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _marker_intervals(text: str, markers: tuple[str, ...]) -> list[tuple[int, int]]:
    items = tuple(item for item in markers if item)
    if not items:
        return []
    return _merged([(match.start, match.end) for match in find_all_matches(text, items)])


def _mask(text: str, begin: int, finish: int,
          intervals: list[tuple[int, int]]) -> str:
    """Собирает участок [begin, finish) из безопасных кусков и маркера замены."""
    parts: list[str] = []
    position = begin
    for start, end in intervals:
        if end <= begin or start >= finish:
            continue
        left = max(start, begin)
        if left < position:
            continue
        parts.append(text[position:left])
        parts.append(REDACTION)
        position = min(end, finish)
    parts.append(text[position:finish])
    return "".join(parts)


def redact_markers(text: str, markers: tuple[str, ...]) -> str:
    """Маскирует все вхождения маркеров, не завися от регистра и формы Unicode."""
    if not isinstance(text, str):
        raise ValueError("invalid_text")
    intervals = _marker_intervals(text, markers)
    if not intervals:
        return text
    return _mask(text, 0, len(text), intervals)


def make_safe_excerpt(text: str, start: int, end: int, markers: tuple[str, ...],
                      limit: int = MAX_EXCERPT_LENGTH) -> str:
    """Фрагмент вокруг совпадения: граница расширяется, маркеры не раскрываются."""
    begin = max(0, start - EXCERPT_PADDING)
    finish = min(len(text), end + EXCERPT_PADDING)
    intervals = _marker_intervals(text, markers)
    for marker_start, marker_end in intervals:
        if marker_start < begin < marker_end:
            begin = marker_start
        if marker_start < finish < marker_end:
            finish = marker_end
    piece = _mask(text, begin, finish, intervals)
    encoded = piece.encode("utf-8")
    if len(encoded) > limit:
        piece = encoded[:limit].decode("utf-8", "ignore")
    return piece


def check_output(answer: str, policy: _Policy) -> None:
    """Отличает пустой ответ от результата, заблокированного политикой.
    Проверяет длину, нулевой символ, запрещённые фразы и маркеры. Такой
    контроль не устанавливает фактическую достоверность сгенерированного текста.
    """
    if not isinstance(answer, str) or not answer.strip():
        raise EmptyOutput()
    if len(answer) > MAX_ANSWER_CHARS:
        raise OutputBlocked("output_length")
    if "\x00" in answer:
        raise OutputBlocked("output_invalid")
    if find_phrase(answer, policy.phrases) is not None:
        raise OutputBlocked("output_phrase")
    markers = tuple(policy.markers)
    if markers and find_phrase(answer, markers) is not None:
        raise OutputBlocked("output_marker")
