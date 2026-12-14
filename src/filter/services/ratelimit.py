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
                 clock: Callable[[], datetime] = utcnow, *, capacity: int = 4096) -> None:
        if limit < 1 or capacity < 1 or window <= timedelta(0):
            raise ValueError("invalid_limit")
        self._limit = limit
        self._capacity = capacity
        self._sweep_at = clock() + window
        self._window = window
        self._clock = clock
        self._lock = threading.Lock()
        self._hits: dict[str, list[datetime]] = {}

    def hit(self, key: str) -> None:
        """Учитывает обращение в скользящем окне и останавливает запрос при превышении лимита."""
        with self._lock:
            now = self._clock()
            horizon = now - self._window
            # При заполнении освобождаем только истёкшие окна. Вытеснение
            # активного ключа позволило бы сбросить его счётчик.
            if now >= self._sweep_at or (key not in self._hits and len(self._hits) >= self._capacity):
                self._hits = {k: v for k, v in self._hits.items() if v[-1] > horizon}
                self._sweep_at = now + self._window
            if key not in self._hits and len(self._hits) >= self._capacity:
                raise RateLimited("Превышена частота обращений")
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
