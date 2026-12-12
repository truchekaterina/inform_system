"""Доверенный manifest источников и проверка выдачи (раздел 7, правило A)."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256

from src.filter.domain.knowledge import Claim

MAX_CHUNKS = 1024
MAX_CONTEXT_BYTES = 65536


class ProvenanceError(Exception):
    """Нарушение доверия к источнику: причина и ссылки на доказательства."""

    def __init__(self, reason: str, evidence: tuple[str, ...] = ()) -> None:
        super().__init__(reason)
        self.reason = reason
        self.evidence = evidence


@dataclass(frozen=True, order=True)
class ChunkKey:
    source: str
    document: str
    version: str


@dataclass(frozen=True)
class ManifestEntry:
    document_id: str
    version_id: str
    content_sha256: str
    claims: tuple[Claim, ...]
    state: str
    valid_from: datetime
    valid_to: datetime | None
    scope: str

    def is_current(self, now: datetime) -> bool:
        if self.state != "active":
            return False
        if self.valid_from > now:
            return False
        return self.valid_to is None or now < self.valid_to


@dataclass(frozen=True)
class SourceManifest:
    source_id: str
    active: bool
    manifest_version: str
    manifest_hash: str
    entries: Mapping[tuple[str, str], ManifestEntry]

    def entry(self, document_id: str, version_id: str) -> ManifestEntry | None:
        return self.entries.get((document_id, version_id))


@dataclass(frozen=True)
class Chunk:
    key: ChunkKey
    text: str
    digest: str
    claims: tuple[Claim, ...]


def verified_context(chunks: Iterable[Chunk], manifests: Mapping[str, SourceManifest],
                     now: datetime) -> bytes:
    """Проверяет каждый фрагмент по manifest и возвращает склеенный доверенный контекст."""
    ordered = sorted(chunks, key=lambda item: item.key)
    if not ordered:
        raise ProvenanceError("no_context")
    if len(ordered) > MAX_CHUNKS:
        raise ProvenanceError("technical_error", ("retrieval_size",))

    seen: dict[ChunkKey, bytes] = {}
    total = 0
    for chunk in ordered:
        manifest = manifests.get(chunk.key.source)
        if manifest is None:
            raise ProvenanceError("source_unknown", (chunk.key.source,))
        if not manifest.active:
            raise ProvenanceError("source_disabled", (chunk.key.source,))
        entry = manifest.entry(chunk.key.document, chunk.key.version)
        if entry is None:
            raise ProvenanceError("source_invalid_version",
                                  (f"{chunk.key.document}@{chunk.key.version}",))
        data = chunk.text.encode("utf-8")
        if not data:
            raise ProvenanceError("source_integrity_error", (f"{chunk.key.document}@{chunk.key.version}",))
        if sha256(data).hexdigest() != chunk.digest or entry.content_sha256 != chunk.digest:
            raise ProvenanceError("source_integrity_error",
                                  (f"{chunk.key.document}@{chunk.key.version}",))
        if entry.claims != chunk.claims:
            raise ProvenanceError("source_integrity_error",
                                  (f"{chunk.key.document}@{chunk.key.version}",))
        if not chunk.claims:
            raise ProvenanceError("source_integrity_error",
                                  (f"{chunk.key.document}@{chunk.key.version}",))
        if not entry.is_current(now):
            raise ProvenanceError("source_invalid_version",
                                  (f"{chunk.key.document}@{chunk.key.version}",))
        total += len(data) + 1
        if total - 1 > MAX_CONTEXT_BYTES:
            raise ProvenanceError("technical_error", ("context_size",))
        seen[chunk.key] = data

    return b"\n".join(seen[key] for key in sorted(seen))


def context_digest(context: bytes) -> str:
    return sha256(context).hexdigest()
