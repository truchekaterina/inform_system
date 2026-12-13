"""Проверка происхождения документов и фрагментов до генерации.
Сопоставляет данные поиска с утверждёнными версиями источника.
Сходство векторов не участвует в решении о доверии.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from typing import Any
from uuid import UUID

from src.filter.domain.chunking import Candidate, fragment_id, spans
from src.filter.domain.knowledge import Claim
from src.filter.domain.limits import (
    MAX_CONTEXT_BYTES,
    MAX_CONTEXT_DOCUMENTS,
    MAX_DOCUMENT_BYTES,
)


class SnapshotError(Exception):
    """Снимок не может быть построен: генерация запрещена."""

    def __init__(self, reason: str, detail: str | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


def parse_claims(raw: Any) -> tuple[Claim, ...]:
    """Разбирает утверждения документа и manifest по одной схеме.
    Ошибочная структура прерывает сборку снимка. Сверка значений с графом идёт отдельно.
    """
    if not isinstance(raw, list):
        raise SnapshotError("manifest_invalid")
    result = []
    for item in raw:
        if not isinstance(item, dict):
            raise SnapshotError("manifest_invalid")
        try:
            result.append(Claim(subject=item["subject"], scope=item["scope"],
                                predicate=item["predicate"], value=item["value"],
                                unit=item.get("unit")))
        except (KeyError, ValueError):
            raise SnapshotError("manifest_invalid") from None
    return tuple(result)


class ProvenanceError(Exception):
    """Нарушение доверия к источнику: причина и ссылки на доказательства."""

    def __init__(self, reason: str, evidence: tuple[str, ...] = ()) -> None:
        super().__init__(reason)
        self.reason = reason
        self.evidence = evidence


@dataclass(frozen=True, order=True)
class ChunkKey:
    """Различает одноимённые документы разных источников и версии одного документа."""
    source: str
    document: str
    version: str


@dataclass(frozen=True)
class ManifestEntry:
    """Утверждённые атрибуты версии для сверки с фактическим текстом и утверждениями."""
    document_id: str
    version_id: str
    content_sha256: str
    claims: tuple[Claim, ...]
    state: str
    valid_from: datetime
    valid_to: datetime | None
    scope: str

    def is_current(self, now: datetime) -> bool:
        """Допускает только активную запись с начала срока включительно до конца исключительно."""
        if self.state != "active":
            return False
        if self.valid_from > now:
            return False
        return self.valid_to is None or now < self.valid_to


@dataclass(frozen=True)
class SourceManifest:
    """Состояние источника и перечень версий на момент чтения снимка."""
    source_id: str
    active: bool
    manifest_version: str
    manifest_hash: str
    entries: Mapping[tuple[str, str], ManifestEntry]

    def entry(self, document_id: str, version_id: str) -> ManifestEntry | None:
        return self.entries.get((document_id, version_id))


@dataclass(frozen=True)
class Chunk:
    """Полный текст версии и найденные в нём фрагменты с координатами."""
    key: ChunkKey
    text: str
    digest: str
    claims: tuple[Claim, ...]
    document_version_id: UUID | None = None
    topic_id: str | None = None
    fragments: tuple[Candidate, ...] = ()


Offsets = Callable[[str], list[tuple[int, int]]]


def verified_fragments(chunk: Chunk, offsets: Offsets) -> str:
    """Восстанавливаем границы из проверенного оригинала, независимо от индекса."""
    # Пересчитанный хеш подменённого фрагмента может совпасть с записью индекса.
    # Поэтому заново определяем границы и сравниваем срез с проверенным оригиналом.
    bounds = spans(chunk.text, offsets(chunk.text))
    pieces = []
    previous_end = 0
    for hit in sorted(chunk.fragments, key=lambda x: x.ordinal):
        digest = sha256(hit.body.encode()).hexdigest()
        version = chunk.document_version_id
        if (version is None or hit.document_version_id != version
                or not 0 <= hit.ordinal < len(bounds)
                or bounds[hit.ordinal] != (hit.start, hit.end)
                or chunk.text[hit.start:hit.end] != hit.body
                or digest != hit.chunk_hash
                or hit.chunk_id != fragment_id(version, hit.ordinal, hit.start, digest)):
            raise ProvenanceError("source_integrity_error", (str(hit.chunk_id),))
        if hit.start > previous_end and pieces:
            pieces.append("\n")
        pieces.append(chunk.text[max(previous_end, hit.start):hit.end])
        previous_end = hit.end
    if not pieces:
        raise ProvenanceError("source_integrity_error")
    return "".join(pieces)


def verified_context(chunks: Iterable[Chunk], manifests: Mapping[str, SourceManifest],
                     now: datetime) -> bytes:
    """Проверяет каждый фрагмент по manifest и возвращает склеенный доверенный контекст.

    Повтор одной и той же версии документа не увеличивает размер контекста, но версия
    с тем же идентификатором и другим содержимым отклоняется как нарушение целостности.
    """
    ordered = sorted(chunks, key=lambda item: item.key)
    if not ordered:
        raise ProvenanceError("no_context")
    if len(ordered) > MAX_CONTEXT_DOCUMENTS:
        raise ProvenanceError("technical_error", ("retrieval_size",))

    included: dict[ChunkKey, bytes] = {}
    total = 0
    for chunk in ordered:
        ref = f"{chunk.key.document}@{chunk.key.version}"
        manifest = manifests.get(chunk.key.source)
        if manifest is None or manifest.source_id != chunk.key.source:
            raise ProvenanceError("source_unknown", (chunk.key.source,))
        # Активность источника допускает проверку его версий. Она не доказывает
        # ни целостность текста, ни актуальность конкретной версии.
        if not manifest.active:
            raise ProvenanceError("source_disabled", (chunk.key.source,))
        entry = manifest.entry(chunk.key.document, chunk.key.version)
        if entry is None:
            raise ProvenanceError("source_invalid_version", (ref,))
        data = chunk.text.encode("utf-8")
        if not data:
            raise ProvenanceError("source_integrity_error", (ref,))
        if len(data) > MAX_DOCUMENT_BYTES:
            raise ProvenanceError("technical_error", ("document_size",))
        # Сверяем байты и заявленный хеш с независимой записью manifest.
        # Утверждения хранятся отдельно от текста и требуют собственного сравнения.
        if sha256(data).hexdigest() != chunk.digest or entry.content_sha256 != chunk.digest:
            raise ProvenanceError("source_integrity_error", (ref,))
        if entry.claims != chunk.claims:
            raise ProvenanceError("source_integrity_error", (ref,))
        if not entry.is_current(now):
            raise ProvenanceError("source_invalid_version", (ref,))
        known = included.get(chunk.key)
        if known is not None:
            if known != data:
                raise ProvenanceError("source_integrity_error", (ref,))
            continue
        total += len(data) + 1
        if total - 1 > MAX_CONTEXT_BYTES:
            raise ProvenanceError("technical_error", ("context_size",))
        included[chunk.key] = data

    return b"\n".join(included[key] for key in sorted(included))


def context_digest(context: bytes) -> str:
    """Связывает допуск с точной последовательностью байтов передаваемого контекста."""
    return sha256(context).hexdigest()
