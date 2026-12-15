"""Контракт обмена карточками между Filter, Worker и Registry.
Общие схемы задают обязательные поля, допустимые причины и уровни,
формат попытки и подтверждения приёма.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated, Literal, get_args
from uuid import UUID

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, model_validator

SCHEMA_VERSION = 2
MAX_CYCLE_ATTEMPTS = 2
MAX_CARD_BYTES = 2 * 1024 * 1024

Stage = Literal["search", "provenance", "knowledge", "phrase", "output", "system", "transfer"]
ReasonCode = Literal[
    "no_context", "source_unknown", "source_disabled", "source_invalid_version",
    "source_integrity_error", "knowledge_conflict", "knowledge_unverifiable",
    "transfer_sensitive", "transfer_burst", "transfer_denied",
    "output_blocked", "technical_error", "danger_phrase", "topic_burst",
]
Level = Literal["L3", "L4"]

# Единый контракт транспортных значений: используется и Filter, и Registry.
STAGES: tuple[str, ...] = get_args(Stage)
REASON_CODES: tuple[str, ...] = get_args(ReasonCode)
LEVELS: tuple[str, ...] = get_args(Level)

REASON_STAGES: dict[str, str] = {
    "no_context": "search",
    "source_unknown": "provenance",
    "source_disabled": "provenance",
    "source_invalid_version": "provenance",
    "source_integrity_error": "provenance",
    "knowledge_conflict": "knowledge",
    "knowledge_unverifiable": "knowledge",
    "danger_phrase": "phrase",
    "topic_burst": "phrase",
    "transfer_sensitive": "transfer",
    "transfer_burst": "transfer",
    "transfer_denied": "transfer",
    "output_blocked": "output",
    "technical_error": "system",
}

LEVEL_REASONS: dict[str, str] = {
    "danger_phrase": "L3", "topic_burst": "L4",
    "transfer_sensitive": "L3", "transfer_burst": "L4",
}

HASH_PATTERN = r"^[0-9a-f]{64}$"


def _date_input(value: object) -> datetime | str:
    if not isinstance(value, (datetime, str)) or (isinstance(value, str) and "T" not in value):
        raise ValueError("datetime_required")
    return value


def _utc(value: datetime) -> datetime:
    if value.utcoffset() != timedelta(0):
        raise ValueError("utc_required")
    return value


UtcDate = Annotated[datetime, BeforeValidator(_date_input), AfterValidator(_utc)]
SchemaVersion = Annotated[int, Field(strict=True, ge=SCHEMA_VERSION, le=SCHEMA_VERSION)]


class PriorEvent(BaseModel):
    """Ограниченная запись о предыдущем срабатывании для карточки серии."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    prior_event_id: UUID
    occurred_at: UtcDate
    phrase: str = Field(min_length=1, max_length=256)
    excerpt: str = Field(min_length=1, max_length=512)


class Card(BaseModel):
    """Согласованный формат события между Filter и Registry."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    event_id: UUID
    request_id: UUID
    user_id: UUID
    topic_id: str | None = Field(default=None, min_length=1, max_length=64)
    policy_version_id: UUID | None = None
    created_at: UtcDate
    stage: Stage
    reason_code: ReasonCode
    level: Level | None = None
    question: str = Field(min_length=1, max_length=4096)
    phrase: str | None = Field(default=None, min_length=1, max_length=256)
    excerpt: str | None = Field(default=None, min_length=1, max_length=512)
    evidence_refs: list[str] = Field(default_factory=list, max_length=100)
    prior_events: list[PriorEvent] = Field(default_factory=list, max_length=1000)
    prior_truncated: bool = Field(False, strict=True)

    @model_validator(mode="after")
    def _reason_consistency(self) -> Card:
        """Отклоняет противоречия между причиной, этапом, уровнем и полями истории."""
        if self.stage != REASON_STAGES[self.reason_code]:
            raise ValueError("stage_mismatch")
        expected = LEVEL_REASONS.get(self.reason_code)
        if self.level != expected:
            raise ValueError("level_mismatch")
        if expected is None and (self.phrase or self.excerpt):
            raise ValueError("unexpected_phrase")
        if expected is not None and not (self.phrase and self.excerpt):
            raise ValueError("missing_phrase")
        if self.level != "L4" and (self.prior_events or self.prior_truncated):
            raise ValueError("unexpected_history")
        ids = [item.prior_event_id for item in self.prior_events]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate_prior_event")
        if self.event_id in ids:
            raise ValueError("self_reference")
        return self


class CardEnvelope(BaseModel):
    """Отделяет данные конкретной попытки доставки от неизменной карточки."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: SchemaVersion
    attempt_no: int = Field(ge=1, strict=True)
    payload_hash: str = Field(pattern=HASH_PATTERN)
    card: Card


class Ack(BaseModel):
    """Подтверждение реестра, которое клиент сверяет с отправленной карточкой."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: SchemaVersion
    event_id: UUID
    accepted_at: UtcDate
    attempt_no: int = Field(ge=1, strict=True)
    accepted_attempt: int = Field(ge=1, strict=True)
    payload_hash: str = Field(pattern=HASH_PATTERN)
