"""Единая точка получения текущего времени приложения (UTC, aware).

Время PostgreSQL (`clock_timestamp()`) используется там, где важна транзакционная
и конкурентная согласованность (события, очередь, сессии в БД). Этот модуль нужен
только для вычислений вне БД: окна ограничителей частоты и сроки жизни сессий.
"""
from __future__ import annotations

from datetime import UTC, datetime


def utcnow() -> datetime:
    return datetime.now(UTC)
