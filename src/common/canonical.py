"""Каноническое представление и хеши контрактов (раздел 8.1 ТЗ)."""
from __future__ import annotations

import json
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any
from uuid import UUID


class CanonicalError(ValueError):
    """Данные нельзя однозначно представить для воспроизводимой сверки."""
    pass


def canonical_json(obj: Any) -> bytes:
    """UTF-8, sort_keys, компактные разделители, без ASCII-экранирования."""
    try:
        return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                          allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as exc:  # pragma: no cover - защитный путь
        raise CanonicalError(str(exc)) from None


def sha256_hex(data: bytes) -> str:
    """Вычисляет отпечаток точных байтов. Для сравнения объектов сначала нужна канонизация."""
    return sha256(data).hexdigest()


def canonical_hash(obj: Any) -> str:
    """Вычисляет хеш объекта после приведения к согласованному JSON-представлению."""
    return sha256_hex(canonical_json(obj))


def utc_iso(value: datetime) -> str:
    """UTC с микросекундами и суффиксом Z."""
    if value.utcoffset() is None:
        raise CanonicalError("timezone_required")
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def parse_utc(text: str) -> datetime:
    """Разбирает отметку времени для сопоставления сроков действия данных."""
    value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if value.utcoffset() is None:
        raise CanonicalError("timezone_required")
    return value.astimezone(UTC)


def _iso(value) -> str:
    """Дата либо уже строка (jsonb), либо datetime."""
    if isinstance(value, datetime):
        return utc_iso(value)
    return utc_iso(parse_utc(str(value)))


def normalise_card(card: dict) -> dict:
    """Приводит карточку к каноническому виду до вычисления payload_hash."""
    result = dict(card)
    result["event_id"] = str(UUID(str(card["event_id"])))
    result["request_id"] = str(UUID(str(card["request_id"])))
    result["user_id"] = str(UUID(str(card["user_id"])))
    if card.get("policy_version_id") is not None:
        result["policy_version_id"] = str(UUID(str(card["policy_version_id"])))
    result["created_at"] = _iso(card["created_at"])
    prior = []
    for item in card.get("prior_events", []):
        prior.append({
            "prior_event_id": str(UUID(str(item["prior_event_id"]))),
            "occurred_at": _iso(item["occurred_at"]),
            "phrase": item["phrase"],
            "excerpt": item["excerpt"],
        })
    prior.sort(key=lambda item: (item["occurred_at"], item["prior_event_id"]))
    result["prior_events"] = prior
    return result


def payload_hash(card: dict) -> str:
    """SHA-256 канонического JSON только полей card."""
    return canonical_hash(normalise_card(card))