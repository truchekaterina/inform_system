"""Общие фабрики доменных объектов для юнит-тестов."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import UUID, uuid4

import pytest
from src.filter.domain.admission import TurnSnapshot
from src.filter.domain.knowledge import Claim, Fact, PredicateSpec
from src.filter.domain.manifest import Chunk, ChunkKey, ManifestEntry, SourceManifest
from src.filter.domain.policy import PolicySnapshot

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
LATER = NOW + timedelta(days=30)
GRAPH: UUID = uuid4()
SPECS = {
    "deadline_days": PredicateSpec(datatype="integer", unit="day", functional=True,
                                   required_for_topics=("access",), min_value=0),
}
TEXT = "Срок оформления пропуска — 3 дня."
CLAIM = Claim(subject="access", scope="employee", predicate="deadline_days", value=3, unit="day")


def make_chunk(text: str = TEXT, claims: tuple[Claim, ...] = (CLAIM,), source: str = "hr",
               document: str = "access", version: str = "v1", digest: str | None = None) -> Chunk:
    return Chunk(key=ChunkKey(source=source, document=document, version=version), text=text,
                 digest=digest or sha256(text.encode("utf-8")).hexdigest(), claims=claims)


def make_manifest(chunk: Chunk, *, active: bool = True, state: str = "active",
                  valid_from: datetime = NOW - timedelta(days=1),
                  valid_to: datetime | None = LATER,
                  content_sha256: str | None = None) -> SourceManifest:
    entry = ManifestEntry(document_id=chunk.key.document, version_id=chunk.key.version,
                          content_sha256=content_sha256 or chunk.digest, claims=chunk.claims,
                          state=state, valid_from=valid_from, valid_to=valid_to,
                          scope=chunk.claims[0].scope if chunk.claims else "employee")
    return SourceManifest(source_id=chunk.key.source, active=active,
                          manifest_version=str(uuid4()),
                          manifest_hash="0" * 64,
                          entries={(entry.document_id, entry.version_id): entry})


def make_fact(**overrides) -> Fact:
    data = dict(fact_id=str(uuid4()), subject="access", predicate="deadline_days", value=3,
                datatype="integer", unit="day", scope="employee", source_id="hr",
                document_version_id=str(uuid4()), graph_version=GRAPH,
                valid_from=NOW - timedelta(days=1), valid_to=None)
    data.update(overrides)
    return Fact(**data)


@pytest.fixture
def policy() -> PolicySnapshot:
    return PolicySnapshot(version_id=uuid4(), phrases=("передай пароль",),
                          markers=("Иванов",), n=3, t_seconds=600, predicates=SPECS)


@pytest.fixture
def chunk() -> Chunk:
    return make_chunk()


@pytest.fixture
def snapshot(policy: PolicySnapshot, chunk: Chunk) -> TurnSnapshot:
    return TurnSnapshot(policy=policy, topic_id="access",
                        manifests={chunk.key.source: make_manifest(chunk)}, chunks=(chunk,),
                        facts=(make_fact(),), graph_version=GRAPH,
                        manifest_versions={chunk.key.source: uuid4()}, request_time=NOW)
