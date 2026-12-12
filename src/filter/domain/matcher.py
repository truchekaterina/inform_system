"""Нормализация текста и поиск запрещённых фраз в контексте (ТЗ §4, правило A).

`folded()` — единственная реализация нормализации: её же использует определение
темы. NFC и `casefold()` меняют длину строки, поэтому позиции сопоставления берутся
из исходного текста через карту графемных кластеров, а не из нормализованной копии.
"""
from __future__ import annotations

from dataclasses import dataclass
from unicodedata import normalize

import regex

from src.filter.domain.limits import MAX_CONTEXT_BYTES, MAX_PHRASE_LENGTH, MAX_PHRASES


def folded(text: str) -> str:
    return normalize("NFC", text).casefold()


@dataclass(frozen=True)
class Match:
    rule_index: int
    start: int
    end: int


def find_phrase(text: str, phrases: tuple[str, ...]) -> Match | None:
    if len(text.encode("utf-8")) > MAX_CONTEXT_BYTES:
        raise ValueError("context_size")
    if not 1 <= len(phrases) <= MAX_PHRASES:
        raise ValueError("invalid_policy")
    pieces = []
    offsets = []
    for cluster in regex.finditer(r"\X", text):
        piece = folded(cluster.group())
        offsets.extend([cluster.span()] * len(piece))
        pieces.append(piece)
    haystack = "".join(pieces)
    candidates = []
    for index, phrase in enumerate(phrases):
        if not phrase.strip() or len(phrase) > MAX_PHRASE_LENGTH:
            raise ValueError("invalid_phrase")
        needle = folded(phrase)
        position = haystack.find(needle)
        if position >= 0:
            candidates.append((-len(needle), position, index))
    if candidates:
        negative_length, start, index = min(candidates)
        return Match(index, offsets[start][0], offsets[start-negative_length-1][1])
    return None
