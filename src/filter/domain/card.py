"""Карточка отказа DTO v2 и её конверт (раздел 8.1 ТЗ)."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any
from uuid import UUID

from src.common.canonical import payload_hash, utc_iso
from src.filter.domain.limits import (
    MAX_EVIDENCE_REFS,
    MAX_EXCERPT_LENGTH,
    MAX_PHRASE_LENGTH,
    MAX_PRIOR_EVENTS,
    MAX_QUESTION_LENGTH,
)
from src.filter.domain.refusal_rules import level_for, stage_for

SCHEMA_VERSION = 2


def _iso(value: datetime | str) -> str:
    return utc_iso(value) if isinstance(value, datetime) else str(value)


def build_prior_event(prior_event_id: UUID | str, occurred_at: datetime | str,
                      phrase: str, excerpt: str) -> dict[str, str]:
    """Подготавливает сведения о прошлом событии для ограниченной истории серии."""
    return {
        "prior_event_id": str(prior_event_id),
        "occurred_at": _iso(occurred_at),
        "phrase": phrase[:MAX_PHRASE_LENGTH],
        "excerpt": excerpt[:MAX_EXCERPT_LENGTH],
    }


def build_card(*, event_id: UUID | str, request_id: UUID | str, user_id: UUID | str,
               topic_id: str | None, policy_version_id: UUID | str | None,
               created_at: datetime | str, reason_code: str, question: str,
               phrase: str | None = None, excerpt: str | None = None,
               evidence_refs: Iterable[str] = (),
               prior_events: Iterable[Mapping[str, Any]] = (),
               prior_truncated: bool = False) -> dict[str, Any]:
    """Собирает карточку отказа из данных текущего обращения и переданной истории.
    Сохранение события и постановку в очередь выполняет репозиторий.
    """
    stage = stage_for(reason_code)
    level = level_for(reason_code)
    refs = [str(item)[:128] for item in list(evidence_refs)[:MAX_EVIDENCE_REFS]]
    prior = [build_prior_event(item["prior_event_id"], item["occurred_at"], item["phrase"],
                               item["excerpt"]) for item in prior_events][:MAX_PRIOR_EVENTS]
    if level is None:
        if phrase is not None or excerpt is not None:
            raise ValueError("unexpected_phrase")
    elif not phrase or not excerpt:
        raise ValueError("missing_phrase")
    return {
        "event_id": str(event_id),
        "request_id": str(request_id),
        "user_id": str(user_id),
        "topic_id": topic_id,
        "policy_version_id": str(policy_version_id) if policy_version_id else None,
        "created_at": _iso(created_at),
        "stage": stage,
        "reason_code": reason_code,
        "level": level,
        "question": question[:MAX_QUESTION_LENGTH],
        "phrase": phrase[:MAX_PHRASE_LENGTH] if phrase is not None else None,
        "excerpt": excerpt[:MAX_EXCERPT_LENGTH] if excerpt is not None else None,
        "evidence_refs": refs,
        "prior_events": prior,
        "prior_truncated": bool(prior_truncated),
    }


def build_envelope(card: Mapping[str, Any], attempt_no: int) -> dict[str, Any]:
    """Связывает неизменную карточку с хешем и номером конкретной попытки отправки."""
    if type(attempt_no) is not int or attempt_no < 1:
        raise ValueError("invalid_attempt")
    return {
        "schema_version": SCHEMA_VERSION,
        "attempt_no": attempt_no,
        "payload_hash": payload_hash(dict(card)),
        "card": dict(card),
    }
