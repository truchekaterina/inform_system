"""Предгенерационная проверка: единый снимок и порядок обязательных проверок.

Время берётся из `TurnSnapshot.request_time`: снимок строится на один момент, поэтому
версии документов, факты графа и manifest проверяются согласованно.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType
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
    ChunkKey,
    Offsets,
    ProvenanceError,
    SourceManifest,
    context_digest,
    verified_context,
    verified_fragments,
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
    known_topics: frozenset[str] = frozenset()

    @property
    def claims(self) -> tuple[Claim, ...]:
        return tuple(claim for chunk in self.chunks for claim in chunk.claims)


@dataclass(frozen=True)
class AdmissionDecision:
    """Результат всех проверок допуска с контекстом и ссылками на версии данных.
    Для отправки за пределы системы требуется отдельная проверка разрешения.
    """
    request_id: UUID
    policy_version_id: UUID | None
    topic_id: str
    context_text: str = field(repr=False)
    context_hash: str
    snapshot_refs: Mapping[str, str]
    question: str = field(repr=False)
    documents: tuple[ChunkKey, ...]
    has_sensitive_markers: bool
    context_parts: tuple[str, ...] = field(default=(), repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "snapshot_refs", MappingProxyType(dict(self.snapshot_refs)))

    @property
    def snapshot_refs_json(self) -> dict[str, str]:
        return dict(self.snapshot_refs)


def admit(request_id: UUID, snapshot: TurnSnapshot, offsets: Offsets | None = None,
          *, question: str = "") -> AdmissionDecision:
    """Проверяет снимок целиком и возвращает данные для генерации.
    Нарушение прерывает проверку через DomainDenial. Записью события занимается
    сервис чата, поэтому оператор может применять те же проверки при утверждении.
    """
    policy = snapshot.policy
    if snapshot.graph_version is None or not policy.markers or not all(policy.markers):
        raise DomainDenial("technical_error", "system")

    try:
        # Сначала сверяем полные версии всех кандидатов. Даже документ другой
        # темы из выдачи должен пройти проверку до отбора фрагментов для модели.
        full = verified_context(snapshot.chunks, snapshot.manifests, snapshot.request_time)
        context = full
        selected = []
        if offsets is not None:
            for chunk in snapshot.chunks:
                fragment = verified_fragments(chunk, offsets)
                if chunk.topic_id == snapshot.topic_id:
                    selected.append(fragment)
            if not selected:
                raise ProvenanceError("source_integrity_error")
            context = "\n".join(selected).encode()
        elif any(chunk.fragments or chunk.document_version_id for chunk in snapshot.chunks):
            raise ProvenanceError("technical_error")
    except ProvenanceError as exc:
        raise DomainDenial(exc.reason, stage_for(exc.reason), evidence=exc.evidence) from None

    if not snapshot.facts:
        raise DomainDenial("technical_error", "system")

    try:
        # Граф проверяет обязательные утверждения и их значения в заданной области.
        # Он не оценивает произвольные предложения текста.
        index = build_index(snapshot.facts)
        for chunk in snapshot.chunks:
            topic = chunk.topic_id or snapshot.topic_id
            verify_required_claims(chunk.claims, policy.predicates, topic)
            verify_claims(chunk.claims, index, policy.predicates)
            # В корпусе предмет утверждения может прямо ссылаться на тему справочника.
            subjects = {claim.subject for claim in chunk.claims} & snapshot.known_topics
            if subjects and topic not in subjects:
                raise VerificationError("knowledge_unverifiable")
    except VerificationError as exc:
        raise DomainDenial(exc.reason, stage_for(exc.reason), evidence=exc.evidence) from None
    except ValueError:
        # Некорректный доверенный факт — техническая ошибка, а не отказ документа.
        raise DomainDenial("technical_error", "system") from None

    text = context.decode("utf-8")
    # Для правила C берём тему документа с нарушением, независимо от его ранга.
    # Правило A. Проверяем каждый оригинал, объединённый текст и итоговую выборку.
    # Так фразу нельзя скрыть разбиением на фрагменты. Первое совпадение
    # останавливает генерацию, в событие попадёт маскированная выдержка.
    checks = [(item.text, item.topic_id) for item in sorted(snapshot.chunks, key=lambda x: x.key)]
    checks.extend([(full.decode("utf-8"), snapshot.topic_id), (text, snapshot.topic_id)])
    for checked, topic in dict.fromkeys(checks):
        match = find_phrase(checked, policy.phrases)
        if match is not None:
            raise DomainDenial("danger_phrase", "phrase", topic_id=topic,
                               phrase=policy.redact(policy.phrases[match.rule_index]),
                               excerpt=make_safe_excerpt(checked, match.start, match.end,
                                                         policy.markers))

    # Ссылки позволяют связать решение с конкретными версиями даже после переиндексации.
    refs: dict[str, str] = {f"manifest:{source}": str(version)
                            for source, version in sorted(snapshot.manifest_versions.items())}
    for chunk in snapshot.chunks:
        for hit in chunk.fragments:
            refs[f"chunk:{hit.chunk_id}"] = f"{hit.document_version_id}:{hit.chunk_hash}"
    refs["graph"] = str(snapshot.graph_version)
    documents = tuple(chunk.key for chunk in snapshot.chunks if chunk.topic_id == snapshot.topic_id)
    sensitive = policy.redact(question) != question or policy.redact(text) != text
    return AdmissionDecision(request_id=request_id, policy_version_id=policy.version_id,
                             question=question, documents=documents, has_sensitive_markers=sensitive,
                             topic_id=snapshot.topic_id, context_text=text, context_parts=tuple(selected),
                             context_hash=context_digest(context), snapshot_refs=refs)
