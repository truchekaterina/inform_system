"""Скользящее окно частоты обращений (30 запросов в минуту)."""
from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime, timedelta

from src.common.clock import utcnow
from src.common.errors import RateLimited


class RateWindow:
    """In-memory окно, потокобезопасное в пределах процесса.

    Счётчики сбрасываются при перезапуске: для нескольких процессов нужен общий
    счётчик (Redis/БД), это ограничение зафиксировано в docs/decisions.md.
    """

    def __init__(self, limit: int = 30, window: timedelta = timedelta(minutes=1),
                 clock: Callable[[], datetime] = utcnow) -> None:
        if limit < 1:
            raise ValueError("invalid_limit")
        self._limit = limit
        self._window = window
        self._clock = clock
        self._lock = threading.Lock()
        self._hits: dict[str, list[datetime]] = {}

    def hit(self, key: str) -> None:
        """Учитывает обращение в скользящем окне и останавливает запрос при превышении лимита."""
        now = self._clock()
        horizon = now - self._window
        with self._lock:
            items = [item for item in self._hits.get(key, ()) if item > horizon]
            if len(items) >= self._limit:
                self._hits[key] = items
                raise RateLimited("Превышена частота обращений")
            items.append(now)
            self._hits[key] = items

    def reset(self, key: str) -> None:
        """Очищает историю ограничителя частоты."""
        with self._lock:
            self._hits.pop(key, None)
