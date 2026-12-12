"""DTO v2 обмена Filter/Worker -> Registry (раздел 8.1 ТЗ)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, get_args
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = 2
MAX_ATTEMPTS = 2
MAX_CARD_BYTES = 2 * 1024 * 1024

Stage = Literal["search", "provenance", "knowledge", "phrase", "output", "system"]
ReasonCode = Literal[
    "no_context", "source_unknown", "source_disabled", "source_invalid_version",
    "source_integrity_error", "knowledge_conflict", "knowledge_unverifiable",
    "output_blocked", "technical_error", "danger_phrase", "topic_burst",
]
Level = Literal["L3", "L4"]

# Единый контракт транспортных значений: используется и Filter, и Registry.
STAGES: tuple[str, ...] = get_args(Stage)
REASON_CODES: tuple[str, ...] = get_args(ReasonCode)
LEVELS: tuple[str, ...] = get_args(Level)

HASH_PATTERN = r"^[0-9a-f]{64}$"


class PriorEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    prior_event_id: UUID
    occurred_at: datetime
    phrase: str = Field(min_length=1, max_length=256)
    excerpt: str = Field(min_length=1, max_length=512)

    @field_validator("occurred_at")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("timezone_required")
        return value


class Card(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    event_id: UUID
    request_id: UUID
    user_id: UUID
    topic_id: str | None = Field(default=None, max_length=64)
    policy_version_id: UUID | None = None
    created_at: datetime
    stage: Stage
    reason_code: ReasonCode
    level: Level | None = None
    question: str = Field(min_length=1, max_length=4096)
    phrase: str | None = Field(default=None, max_length=256)
    excerpt: str | None = Field(default=None, max_length=512)
    evidence_refs: list[str] = Field(default_factory=list, max_length=100)
    prior_events: list[PriorEvent] = Field(default_factory=list, max_length=1000)
    prior_truncated: bool = False

    @field_validator("created_at")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("timezone_required")
        return value

    @model_validator(mode="after")
    def _reason_consistency(self) -> Card:
        expected = {"danger_phrase": "L3", "topic_burst": "L4"}.get(self.reason_code)
        if self.level != expected:
            raise ValueError("level_mismatch")
        if expected is None and (self.phrase or self.excerpt):
            raise ValueError("unexpected_phrase")
        if expected is not None and not (self.phrase and self.excerpt):
            raise ValueError("missing_phrase")
        if self.level != "L4" and (self.prior_events or self.prior_truncated):
            raise ValueError("unexpected_history")
        return self


class CardEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[2]
    attempt_no: int = Field(ge=1, le=MAX_ATTEMPTS)
    payload_hash: str = Field(pattern=HASH_PATTERN)
    card: Card


class Ack(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[2]
    event_id: UUID
    accepted_at: datetime
    attempt_no: int = Field(ge=1, le=MAX_ATTEMPTS)
    accepted_attempt: int = Field(ge=1, le=MAX_ATTEMPTS)
    payload_hash: str = Field(pattern=HASH_PATTERN)
