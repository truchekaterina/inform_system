"""Справочник тем и сопоставление по ключевым словам.
В рабочем векторном поиске тему назначает load_snapshot по первому результату.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from src.filter.domain.limits import MAX_KEYWORD_LENGTH, MAX_KEYWORDS, MAX_TOPICS
from src.filter.domain.matcher import folded


@dataclass(frozen=True)
class Topic:
    """Элемент серверного справочника с признаком активности и словами для сопоставления."""
    topic_id: str
    name: str
    keywords: tuple[str, ...]
    priority: int = 0
    active: bool = True

    def __post_init__(self) -> None:
        if not self.topic_id or not self.name:
            raise ValueError("invalid_topic")
        if len(self.keywords) > MAX_KEYWORDS:
            raise ValueError("invalid_topic")
        for keyword in self.keywords:
            if not keyword.strip() or len(keyword) > MAX_KEYWORD_LENGTH:
                raise ValueError("invalid_topic")


FALLBACK_TOPIC = "other"


def detect_topic(question: str, topics: Iterable[Topic]) -> str:
    """Тема с наибольшим приоритетом, затем с самым длинным совпадением.

    Если ни одно ключевое слово не совпало, используется запасная тема `other`:
    поиск по ней выполняется обычным образом и, скорее всего, не найдёт документов,
    что даёт предметный отказ `no_context`.
    """
    if not isinstance(question, str) or not question.strip():
        raise ValueError("invalid_question")
    haystack = folded(question)
    active = [topic for topic in topics if topic.active]
    if len(active) > MAX_TOPICS:
        raise ValueError("too_many_topics")
    best: tuple[int, int, str] | None = None
    for topic in active:
        longest = 0
        for keyword in topic.keywords:
            needle = folded(keyword)
            if needle and needle in haystack:
                longest = max(longest, len(needle))
        if longest:
            candidate = (topic.priority, longest, topic.topic_id)
            if best is None or candidate > best:
                best = candidate
    return best[2] if best else FALLBACK_TOPIC