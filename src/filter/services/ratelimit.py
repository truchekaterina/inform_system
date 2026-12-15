"""Скользящее окно частоты обращений (30 запросов в минуту)."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta

from src.common.errors import RateLimited


class RateWindow:
    """In-memory окно, потокобезопасное в пределах процесса.

    Счётчики сбрасываются при перезапуске: для нескольких процессов нужен общий
    счётчик (Redis/БД), это ограничение зафиксировано в docs/decisions.md.
    """

    def __init__(self, limit: int = 30, window: timedelta = timedelta(minutes=1),
                 clock: Callable[[], datetime] | None = None, *, capacity: int = 4096) -> None:
        if limit < 1 or capacity < 1 or window <= timedelta(0):
            raise ValueError("invalid_limit")
        self._limit = limit
        self._capacity = capacity
        # На свежем runner начало окна может быть отрицательным. У монотонных
        # секунд нет календарной эпохи, поэтому не переводим их в datetime.
        self._clock = time.monotonic if clock is None else lambda: clock().timestamp()
        self._window = window.total_seconds()
        self._sweep_at = self._clock() + self._window
        self._lock = threading.Lock()
        self._hits: dict[str, list[float]] = {}

    def hit(self, key: str) -> None:
        """Учитывает обращение в скользящем окне и останавливает запрос при превышении лимита."""
        self._check(key, record=True)

    def check(self, key: str) -> None:
        """Проверка перед входом не должна засчитывать успешный вход как ошибку."""
        self._check(key, record=False)

    def _check(self, key: str, *, record: bool) -> None:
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
            if record:
                items.append(now)
                self._hits[key] = items

    def reset(self, key: str) -> None:
        """Очищает историю ограничителя частоты."""
        with self._lock:
            self._hits.pop(key, None)
