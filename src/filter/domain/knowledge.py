from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from typing import Mapping


@dataclass(frozen=True, order=True)
class ChunkKey:
    source: str
    document: str
    version: str
    chunk: str


@dataclass(frozen=True)
class Claim:
    subject: str
    scope: str
    predicate: str
    value: int
    unit: str

    def validate(self):
        if not (self.subject and self.scope and self.predicate == "deadline_days"
                and self.unit == "day" and type(self.value) is int and self.value >= 0):
            raise ValueError("unverifiable")


@dataclass(frozen=True)
class Chunk:
    key: ChunkKey
    text: str
    digest: str
    claims: tuple[Claim, ...]


@dataclass(frozen=True)
class ApprovedChunk:
    digest: str
    claims: tuple[Claim, ...]
    active: bool
    valid_from: datetime
    valid_to: datetime


def verified_context(chunks: tuple[Chunk, ...], manifest: Mapping[ChunkKey, ApprovedChunk],
                     active_facts: tuple[Claim, ...], now: datetime) -> bytes:
    """Сверяет выдачу с утверждённым манифестом и действующим срезом графа."""
    if not chunks or len(chunks) > 1024:
        raise ValueError("retrieval_size")
    seen = {}
    total = 0
    for chunk in chunks:
        data = chunk.text.encode("utf-8")
        total += len(data) + 1
        if not data or total - 1 > 65536:
            raise ValueError("context_size")
        entry = manifest.get(chunk.key)
        if (not entry or not entry.active or not entry.valid_from <= now < entry.valid_to
                or entry.digest != chunk.digest or chunk.digest != sha256(data).hexdigest()
                or not chunk.claims or entry.claims != chunk.claims):
            raise ValueError("provenance_invalid")
        seen[chunk.key] = data

    graph = {}
    for fact in active_facts:
        fact.validate()
        graph.setdefault((fact.subject, fact.scope, fact.predicate), set()).add(fact.value)
    for chunk in chunks:
        for claim in chunk.claims:
            claim.validate()
            values = graph.get((claim.subject, claim.scope, claim.predicate))
            if not values:
                raise ValueError("unverifiable")
            if values != {claim.value}:
                raise ValueError("knowledge_conflict")
    return b"\n".join(seen[key] for key in sorted(seen))
