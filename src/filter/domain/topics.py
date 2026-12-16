"""Проверка тем документов для векторного поиска."""
from __future__ import annotations

from dataclasses import dataclass

from src.filter.domain.limits import MAX_KEYWORD_LENGTH, MAX_KEYWORDS


@dataclass(frozen=True)
class Topic:
    """Элемент серверного справочника с признаком активности и ключевыми словами."""
    topic_id: str
    name: str
    keywords: tuple[str, ...]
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
