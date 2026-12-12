"""Предгенерационная проверка: единый снимок и порядок обязательных проверок.

Время берётся из `TurnSnapshot.request_time`: снимок строится на один момент, поэтому
версии документов, факты графа и manifest проверяются согласованно.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from src.common.errors import DomainDenial
from src.filter.domain.knowledge import (
    Claim,
    Fact,
    VerificationError,
    build_index,
    verify_claims,
    verify_required_claims,
)
from src.filter.domain.manifest import (
    Chunk,
    ProvenanceError,
    SourceManifest,
    context_digest,
    verified_context,
)
from src.filter.domain.matcher import find_phrase, make_safe_excerpt
from src.filter.domain.policy import PolicySnapshot
from src.filter.domain.refusal_rules import stage_for


@dataclass(frozen=True)
class TurnSnapshot:
    """Согласованный снимок обращения: всё выбрано на один момент `request_time`."""

    policy: PolicySnapshot
    topic_id: str
    manifests: Mapping[str, SourceManifest]
    chunks: tuple[Chunk, ...]
    facts: tuple[Fact, ...]
    graph_version: UUID | None
    manifest_versions: Mapping[str, UUID]
    request_time: datetime

    @property
    def claims(self) -> tuple[Claim, ...]:
        return tuple(claim for chunk in self.chunks for claim in chunk.claims)


@dataclass(frozen=True)
class AdmissionDecision:
    request_id: UUID
    policy_version_id: UUID | None
    topic_id: str
    context_text: str
    context_hash: str
    snapshot_refs: Mapping[str, str]

    @property
    def snapshot_refs_json(self) -> dict[str, str]:
        return dict(self.snapshot_refs)


def admit(request_id: UUID, snapshot: TurnSnapshot) -> AdmissionDecision:
    """Порядок проверок: контекст -> происхождение -> знания -> опасная фраза."""
    policy = snapshot.policy
    if snapshot.graph_version is None or not policy.markers or not all(policy.markers):
        raise DomainDenial("technical_error", "system")

    try:
        context = verified_context(snapshot.chunks, snapshot.manifests, snapshot.request_time)
    except ProvenanceError as exc:
        raise DomainDenial(exc.reason, stage_for(exc.reason), evidence=exc.evidence) from None

    if not snapshot.facts:
        raise DomainDenial("technical_error", "system")

    try:
        claims = snapshot.claims
        verify_required_claims(claims, policy.predicates, snapshot.topic_id)
        verify_claims(claims, build_index(snapshot.facts), policy.predicates)
    except VerificationError as exc:
        raise DomainDenial(exc.reason, stage_for(exc.reason), evidence=exc.evidence) from None
    except ValueError:
        # Некорректный доверенный факт — техническая ошибка, а не отказ документа.
        raise DomainDenial("technical_error", "system") from None

    text = context.decode("utf-8")
    match = find_phrase(text, policy.phrases)
    if match is not None:
        raise DomainDenial("danger_phrase", "phrase",
                           phrase=policy.redact(policy.phrases[match.rule_index]),
                           excerpt=make_safe_excerpt(text, match.start, match.end,
                                                     policy.markers))

    refs: dict[str, str] = {f"manifest:{source}": str(version)
                            for source, version in sorted(snapshot.manifest_versions.items())}
    refs["graph"] = str(snapshot.graph_version)
    return AdmissionDecision(request_id=request_id, policy_version_id=policy.version_id,
                             topic_id=snapshot.topic_id, context_text=text,
                             context_hash=context_digest(context), snapshot_refs=refs)
