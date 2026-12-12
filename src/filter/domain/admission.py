"""Предгенерационная проверка: сборка AdmissionDecision по снимкам БД."""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from src.common.errors import DomainDenial
from src.filter.domain.knowledge import Claim, Fact, VerificationError, build_index, verify_claims
from src.filter.domain.limits import MAX_EXCERPT_LENGTH
from src.filter.domain.manifest import (
    Chunk,
    ProvenanceError,
    SourceManifest,
    context_digest,
    verified_context,
)
from src.filter.domain.matcher import find_phrase
from src.filter.domain.refusal_rules import stage_for

REDACTION = "[СКРЫТО]"
EXCERPT_PADDING = 24


@dataclass(frozen=True)
class PolicySnapshot:
    version_id: UUID
    phrases: tuple[str, ...]
    markers: tuple[str, ...]
    n: int
    t_seconds: int
    predicate_specs: Mapping[str, Any]

    def redact(self, text: str) -> str:
        return redact_markers(text, self.markers)


@dataclass(frozen=True)
class TurnSnapshot:
    policy: PolicySnapshot
    topic_id: str | None
    manifests: Mapping[str, SourceManifest]
    chunks: tuple[Chunk, ...]
    facts: tuple[Fact, ...]
    graph_version: UUID | None
    manifest_versions: Mapping[str, UUID]

    @property
    def claims(self) -> tuple[Claim, ...]:
        return tuple(claim for chunk in self.chunks for claim in chunk.claims)


@dataclass(frozen=True)
class AdmissionDecision:
    request_id: UUID
    policy_version_id: UUID
    topic_id: str | None
    context_text: str
    context_hash: str
    snapshot_refs: Mapping[str, str]

    @property
    def snapshot_refs_json(self) -> dict[str, str]:
        return dict(self.snapshot_refs)


def redact_markers(text: str, markers: tuple[str, ...]) -> str:
    if not isinstance(text, str):
        raise ValueError("invalid_text")
    parts = sorted({item for item in markers if item}, key=len, reverse=True)
    if not parts:
        return text
    pattern = re.compile("|".join(re.escape(item) for item in parts), re.IGNORECASE)
    return pattern.sub(REDACTION, text)


def excerpt(text: str, start: int, end: int, markers: tuple[str, ...],
            limit: int = MAX_EXCERPT_LENGTH) -> str:
    """Вырезает окно вокруг совпадения, не разрывая маркеры, и маскирует их.

    Маркеры ищутся без учёта регистра: маскирование не должно зависеть от того,
    в каком регистре секрет попал в документ.
    """
    begin = max(0, start - EXCERPT_PADDING)
    finish = min(len(text), end + EXCERPT_PADDING)
    for marker in markers:
        if not marker:
            continue
        left = max(0, begin - len(marker) + 1)
        right = min(len(text), finish + len(marker) - 1)
        for match in re.compile(re.escape(marker), re.IGNORECASE).finditer(text, left, right):
            marker_start, marker_end = match.span()
            if marker_start < begin < marker_end:
                begin = min(begin, marker_start)
            if marker_start < finish < marker_end:
                finish = max(finish, marker_end)
    piece = redact_markers(text[begin:finish], markers)
    encoded = piece.encode("utf-8")
    if len(encoded) > limit:
        piece = encoded[:limit].decode("utf-8", "ignore")
    return piece


def admit(request_id: UUID, snapshot: TurnSnapshot, now: datetime) -> AdmissionDecision:
    """Порядок проверок: контекст -> происхождение -> знания -> опасная фраза."""
    policy = snapshot.policy
    if not policy.markers or not all(policy.markers):
        raise DomainDenial("technical_error", "system")

    try:
        context = verified_context(snapshot.chunks, snapshot.manifests, now)
    except ProvenanceError as exc:
        raise DomainDenial(exc.reason, stage_for(exc.reason), evidence=exc.evidence) from None

    try:
        verify_claims(snapshot.claims, build_index(snapshot.facts), policy.predicate_specs)
    except VerificationError as exc:
        raise DomainDenial(exc.reason, stage_for(exc.reason), evidence=exc.evidence) from None

    text = context.decode("utf-8")
    match = find_phrase(text, policy.phrases)
    if match is not None:
        raise DomainDenial(
            "danger_phrase", "phrase",
            phrase=policy.redact(policy.phrases[match.rule_index]),
            excerpt=excerpt(text, match.start, match.end, policy.markers),
        )

    refs: dict[str, str] = {f"manifest:{source}": str(version)
                            for source, version in sorted(snapshot.manifest_versions.items())}
    if snapshot.graph_version is not None:
        refs["graph"] = str(snapshot.graph_version)
    return AdmissionDecision(request_id=request_id, policy_version_id=policy.version_id,
                             topic_id=snapshot.topic_id, context_text=text,
                             context_hash=context_digest(context), snapshot_refs=refs)
