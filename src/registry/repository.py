"""Доступ к registry_db: приём карточек, чтение журнала, выгрузка.

Идемпотентность обеспечивается уникальными ограничениями БД, а не проверкой
`SELECT` перед `INSERT`: повтор с тем же `payload_hash` возвращает исходный ACK,
иная нагрузка или тот же `request_id` с другим `event_id` — конфликт (ТЗ §10).
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from psycopg import errors
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from src.common.canonical import payload_hash
from src.common.contracts import Ack
from src.common.db import Database
from src.common.errors import Conflict, ValidationFailed

CARD_FIELDS = ("event_id, request_id, user_id, created_at, stage, reason_code, level, "
               "payload_hash")
CARD_COLUMNS = ("event_id, request_id, user_id, topic_id, policy_version_id, created_at, "
                "received_at, stage, reason_code, level, payload_hash, card")


class RegistryRepository:
    """Хранит карточки и подтверждения в registry_db независимо от очереди Filter."""
    def __init__(self, db: Database) -> None:
        self._db = db

    def accept(self, card: dict[str, Any], attempt_no: int, declared_hash: str) -> tuple[Ack, bool]:
        """Сохраняет карточку и подтверждение приёма. Второй элемент — создана ли запись."""
        computed = payload_hash(card)
        # Повторно вычисляем хеш в реестре до записи. Сверка защищает
        # от расхождения содержимого, а право отправки проверяет HTTP-слой.
        if computed != declared_hash:
            raise ValidationFailed("payload_hash не совпадает с карточкой")
        inserted = False
        try:
            with self._db.transaction() as conn:
                now = conn.execute("SELECT clock_timestamp()").fetchone()[0]
                # Имена полей — константа модуля, значения передаются параметрами.
                cur = conn.execute(
                    f"INSERT INTO cards ({CARD_COLUMNS}) "  # nosec B608
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (event_id) DO NOTHING",
                    (card["event_id"], card["request_id"], card["user_id"], card["topic_id"],
                     card["policy_version_id"], card["created_at"], now, card["stage"],
                     card["reason_code"], card["level"], computed, Jsonb(card)))
                inserted = cur.rowcount == 1
                # Повтор после потери ответа допустим только с прежним содержимым.
                # Конфликт хешей откатывает транзакцию и не заменяет исходную карточку.
                if not inserted:
                    stored = conn.execute(
                        "SELECT payload_hash FROM cards WHERE event_id = %s",
                        (card["event_id"],)).fetchone()
                    if stored is None or stored[0] != computed:
                        raise Conflict("payload_hash отличается от сохранённого")
                conn.execute(
                    # Сохраняем первое принятие. Повтор получает то же время и номер попытки.
                    "INSERT INTO deliveries (event_id, accepted_at, accepted_attempt) "
                    "VALUES (%s, %s, %s) ON CONFLICT (event_id) DO NOTHING",
                    (card["event_id"], now, attempt_no))
                first = conn.execute(
                    "SELECT accepted_at, accepted_attempt FROM deliveries WHERE event_id = %s",
                    (card["event_id"],)).fetchone()
                ack = Ack(schema_version=2, event_id=card["event_id"],
                          accepted_at=first[0].astimezone(UTC),
                          attempt_no=attempt_no, accepted_attempt=first[1],
                          payload_hash=computed)
        except errors.UniqueViolation:
            raise Conflict("request_id уже зарегистрирован с другим событием") from None
        except errors.CheckViolation:
            raise ValidationFailed("Карточка не согласована с ограничениями реестра") from None
        return ack, inserted

    def get(self, event_id: str) -> dict[str, Any] | None:
        """Читает сохранённое событие и сведения о принятии для сверки доставки."""
        with self._db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute("SELECT card, payload_hash, received_at FROM cards "
                            "WHERE event_id::text = %s", (event_id,))
                return cur.fetchone()

    def list_cards(self, *, limit: int, reason_code: str | None,
                   level: str | None) -> list[dict[str, Any]]:
        """Отбирает страницу карточек реестра по заданным ограничениям выборки."""
        clauses, params = self._filters(reason_code=reason_code, level=level)
        params.append(limit)
        with self._db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(f"SELECT {CARD_FIELDS} FROM cards {clauses} "  # nosec B608 - константы
                            "ORDER BY created_at DESC LIMIT %s", tuple(params))
                return cur.fetchall()

    def export(self, *, start: datetime | None, end: datetime | None,
               reason_code: str | None) -> list[dict[str, Any]]:
        """Читает данные для выгрузки без изменения состояния доставки."""
        clauses, params = self._filters(start=start, end=end, reason_code=reason_code)
        with self._db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(f"SELECT {CARD_FIELDS} FROM cards {clauses} "  # nosec B608 - константы
                            "ORDER BY created_at DESC", tuple(params))
                return cur.fetchall()

    @staticmethod
    def _filters(*, start: datetime | None = None, end: datetime | None = None,
                 reason_code: str | None = None,
                 level: str | None = None) -> tuple[str, list[Any]]:
        """Собирает WHERE из фиксированных условий; значения всегда передаются параметрами."""
        clauses: list[str] = []
        params: list[Any] = []
        if start is not None:
            clauses.append("created_at >= %s")
            params.append(start)
        if end is not None:
            clauses.append("created_at < %s")
            params.append(end)
        if reason_code:
            clauses.append("reason_code = %s")
            params.append(reason_code)
        if level:
            clauses.append("level = %s")
            params.append(level)
        return (("WHERE " + " AND ".join(clauses)) if clauses else ""), params
