"""Скользящее окно частоты обращений (30 запросов в минуту)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Callable

from src.common.errors import RateLimited


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class RateWindow:
    """In-memory окно; счётчики сбрасываются при перезапуске процесса."""

    def __init__(self, limit: int = 30, window: timedelta = timedelta(minutes=1),
                 clock: Callable[[], datetime] = utcnow) -> None:
        if limit < 1:
            raise ValueError("invalid_limit")
        self._limit = limit
        self._window = window
        self._clock = clock
        self._hits: dict[str, list[datetime]] = {}

    def hit(self, key: str) -> None:
        now = self._clock()
        horizon = now - self._window
        items = [item for item in self._hits.get(key, []) if item > horizon]
        if len(items) >= self._limit:
            self._hits[key] = items
            raise RateLimited("Превышена частота обращений")
        items.append(now)
        self._hits[key] = items

    def reset(self, key: str) -> None:
        self._hits.pop(key, None)
