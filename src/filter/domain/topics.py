"""Определение темы запроса по ключевым словам тематического справочника."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable
from unicodedata import normalize

MAX_TOPICS = 200
MAX_KEYWORDS = 200
MAX_KEYWORD_LENGTH = 128


def folded(text: str) -> str:
    return normalize("NFC", text).casefold()


@dataclass(frozen=True)
class Topic:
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


def detect_topic(question: str, topics: Iterable[Topic]) -> str | None:
    """Тема с наибольшим приоритетом, затем с самым длинным совпадением."""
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
    return best[2] if best else None