"""Чтение снимков политики, manifest источников и графа знаний."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg import Connection
from psycopg.rows import dict_row

from src.common.canonical import canonical_hash, parse_utc, sha256_hex
from src.common.errors import ValidationFailed
from src.filter.domain.admission import TurnSnapshot
from src.filter.domain.knowledge import Claim, Fact, VerificationError, validate_trusted_fact
from src.filter.domain.limits import TOP_K
from src.filter.domain.manifest import Chunk, ChunkKey, ManifestEntry, SourceManifest
from src.filter.domain.policy import PolicySnapshot
from src.filter.domain.topics import FALLBACK_TOPIC, Topic
from src.filter.repositories.vectors import retrieve

HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")
VERSION_STATES = ("draft", "active", "superseded", "revoked")


class SnapshotError(Exception):
    """Снимок не может быть построен: генерация запрещена."""

    def __init__(self, reason: str, detail: str | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


def load_topics(conn: Connection) -> tuple[Topic, ...]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT topic_id, name, keywords, priority, active FROM topics "
                    "ORDER BY topic_id")
        rows = cur.fetchall()
    return tuple(Topic(topic_id=row["topic_id"], name=row["name"],
                       keywords=tuple(str(item) for item in row["keywords"]),
                       priority=int(row["priority"]), active=bool(row["active"]))
                 for row in rows)


def load_policy(conn: Connection) -> PolicySnapshot:
    """Активная политика проходит ту же проверку, что и новая версия."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT version_id, phrases, output_markers, n, t_seconds, predicate_specs "
                    "FROM policy_versions WHERE active")
        row = cur.fetchone()
    if row is None:
        raise SnapshotError("policy_missing")
    try:
        return PolicySnapshot.create(
            {"phrases": row["phrases"], "markers": row["output_markers"], "n": int(row["n"]),
             "t_seconds": int(row["t_seconds"]), "predicate_specs": row["predicate_specs"]},
            version_id=row["version_id"])
    except ValidationFailed:
        raise SnapshotError("policy_invalid") from None


def _claims(raw: Any) -> tuple[Claim, ...]:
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


def _entry(item: Any) -> ManifestEntry:
    if not isinstance(item, dict):
        raise SnapshotError("manifest_invalid")
    try:
        entry = ManifestEntry(
            document_id=str(item["document_id"]),
            version_id=str(item["version_id"]),
            content_sha256=str(item["content_sha256"]),
            claims=_claims(item.get("claims", [])),
            state=str(item["state"]),
            valid_from=parse_utc(str(item["valid_from"])),
            valid_to=parse_utc(str(item["valid_to"])) if item.get("valid_to") else None,
            scope=str(item.get("scope", "employee")),
        )
    except (KeyError, TypeError, ValueError):
        raise SnapshotError("manifest_invalid") from None
    if entry.state == "archived":
        raise SnapshotError("archived_requires_operator_review")
    if entry.state not in VERSION_STATES:
        raise SnapshotError("manifest_invalid")
    if not HASH_PATTERN.match(entry.content_sha256):
        raise SnapshotError("manifest_invalid")
    if not entry.document_id.strip() or not entry.version_id.strip() or not entry.scope.strip():
        raise SnapshotError("manifest_invalid")
    if entry.valid_to is not None and entry.valid_to <= entry.valid_from:
        raise SnapshotError("manifest_invalid")
    return entry


def _check_overlaps(entries: dict[tuple[str, str], ManifestEntry]) -> None:
    """Один документ и область не могут иметь пересекающихся действующих версий."""
    groups: dict[tuple[str, str], list[ManifestEntry]] = {}
    for entry in entries.values():
        if entry.state == "active":
            groups.setdefault((entry.document_id, entry.scope), []).append(entry)
    for items in groups.values():
        items.sort(key=lambda entry: entry.valid_from)
        for previous, following in zip(items, items[1:], strict=False):
            if previous.valid_to is None or following.valid_from < previous.valid_to:
                raise SnapshotError("manifest_invalid")


def parse_manifest(source_id: str, payload: Any, manifest_version: UUID,
                   manifest_hash: str, active: bool) -> SourceManifest:
    """Разбирает manifest и отклоняет противоречивые записи доверенных данных."""
    if not isinstance(payload, dict) or not isinstance(payload.get("documents"), list):
        raise SnapshotError("manifest_invalid")
    if canonical_hash(payload) != manifest_hash:
        raise SnapshotError("manifest_hash_mismatch")
    entries: dict[tuple[str, str], ManifestEntry] = {}
    for item in payload["documents"]:
        entry = _entry(item)
        key = (entry.document_id, entry.version_id)
        if key in entries:
            raise SnapshotError("manifest_invalid")
        entries[key] = entry
    _check_overlaps(entries)
    return SourceManifest(source_id=source_id, active=active,
                          manifest_version=str(manifest_version),
                          manifest_hash=manifest_hash, entries=entries)


def load_manifests(conn: Connection, source_ids: tuple[str, ...]) -> dict[str, SourceManifest]:
    if not source_ids:
        return {}
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT source_id, active, manifest, manifest_version, manifest_hash "
                    "FROM sources WHERE source_id = ANY(%s)", (list(source_ids),))
        rows = cur.fetchall()
    return {row["source_id"]: parse_manifest(row["source_id"], row["manifest"],
                                             row["manifest_version"], row["manifest_hash"],
                                             bool(row["active"]))
            for row in rows}


def load_graph_version(conn: Connection) -> UUID | None:
    row = conn.execute("SELECT graph_version FROM graph_meta").fetchone()
    return row[0] if row else None


def load_facts(conn: Connection, graph_version: UUID, now: datetime) -> tuple[Fact, ...]:
    """Факты действующего среза вместе с происхождением и сроком действия."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            'SELECT fact_id, subject, predicate, "object" AS value, datatype, unit, scope, '
            "source_id, document_version_id, graph_version, valid_from, valid_to "
            "FROM knowledge_facts WHERE graph_version = %s AND valid_from <= %s "
            "AND (valid_to IS NULL OR %s < valid_to) ORDER BY fact_id",
            (graph_version, now, now))
        rows = cur.fetchall()
    return tuple(Fact(fact_id=str(row["fact_id"]), subject=row["subject"],
                      predicate=row["predicate"], value=row["value"],
                      datatype=row["datatype"], unit=row["unit"], scope=row["scope"],
                      source_id=row["source_id"],
                      document_version_id=str(row["document_version_id"]),
                      graph_version=row["graph_version"], valid_from=row["valid_from"],
                      valid_to=row["valid_to"]) for row in rows)


def search_chunks(conn: Connection, topic_id: str, question: str,
                  limit: int = TOP_K) -> tuple[Chunk, ...]:
    """Только для сравнения с FTS. Поиск по теме: лексемы вопроса объединяются через OR, ранжирование ts_rank.

    AND-семантика plainto_tsquery отбрасывала естественные вопросы («какой срок…»),
    поэтому запрос строится из тех же лексем, но с дизъюнкцией.
    """
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "WITH query AS ("
            "  SELECT replace(plainto_tsquery('russian', %s)::text, ' & ', ' | ')::tsquery "
            "  AS q) "
            "SELECT d.document_id, d.version_id, d.source_id, d.body, d.claimed_hash, d.claims "
            "FROM documents d, query "
            "WHERE d.topic_id = %s "
            "AND to_tsvector('russian', d.title || ' ' || d.body) @@ query.q "
            "ORDER BY ts_rank(to_tsvector('russian', d.title || ' ' || d.body), query.q) DESC, "
            "d.document_version_id ASC LIMIT %s",
            (question, topic_id, limit))
        rows = cur.fetchall()
    return tuple(Chunk(key=ChunkKey(source=row["source_id"], document=row["document_id"],
                                    version=row["version_id"]),
                       text=row["body"], digest=row["claimed_hash"],
                       claims=_claims(row["claims"])) for row in rows)


def trusted_data_ready(conn: Connection, now: datetime) -> bool:
    policy = load_policy(conn)
    version = load_graph_version(conn)
    if not version:
        return False
    facts = load_facts(conn, version, now)
    if not facts:
        return False
    for fact in facts:
        spec = policy.predicates.get(fact.predicate)
        if spec is None:
            return False
        try:
            validate_trusted_fact(fact, spec)
        except VerificationError:
            return False
    rows = conn.execute(
        "SELECT d.source_id, d.document_id, d.version_id FROM documents d "
        "JOIN sources s USING (source_id) JOIN topics t USING (topic_id) "
        "WHERE s.active AND t.active").fetchall()
    manifests = load_manifests(conn, tuple({row[0] for row in rows}))
    for source, document, revision in rows:
        entry = manifests[source].entry(document, revision)
        if entry and entry.is_current(now):
            return True
    return False


def load_snapshot(conn: Connection, query: list[float], now: datetime) -> TurnSnapshot:
    """Выдача и авторитетные версии читаются в одном REPEATABLE READ."""
    policy = load_policy(conn)
    topics = load_topics(conn)
    active = {topic.topic_id for topic in topics if topic.active}
    hits = retrieve(conn, query)
    versions = list(dict.fromkeys(hit.document_version_id for hit in hits))
    chunks = []
    if versions:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT document_version_id, document_id, version_id, source_id, topic_id, "
                "body, claimed_hash, claims FROM documents WHERE document_version_id = ANY(%s)",
                (versions,))
            rows = {row["document_version_id"]: row for row in cur}
        for version in versions:
            row = rows.get(version)
            if row is None or row["topic_id"] not in active:
                raise SnapshotError("document_or_topic_missing")
            chunks.append(Chunk(
                key=ChunkKey(row["source_id"], row["document_id"], row["version_id"]),
                text=row["body"], digest=row["claimed_hash"], claims=_claims(row["claims"]),
                document_version_id=version, topic_id=row["topic_id"],
                fragments=tuple(hit for hit in hits if hit.document_version_id == version)))
    # Порядок задаётся точным ранжированием с разрешением равенства по UUID и номеру.
    topic_id = chunks[0].topic_id if chunks else FALLBACK_TOPIC
    if topic_id not in active:
        raise SnapshotError("topic_missing")
    source_ids = tuple(sorted({chunk.key.source for chunk in chunks}))
    manifests = load_manifests(conn, source_ids)
    graph_version = load_graph_version(conn)
    if graph_version is None:
        raise SnapshotError("graph_missing")
    facts = load_facts(conn, graph_version, now) if chunks else ()
    return TurnSnapshot(policy=policy, topic_id=topic_id, manifests=manifests, chunks=tuple(chunks),
                        facts=facts, graph_version=graph_version,
                        manifest_versions={source: UUID(manifest.manifest_version)
                                           for source, manifest in manifests.items()},
                        request_time=now, known_topics=frozenset(t.topic_id for t in topics))


def body_hash(text: str) -> str:
    return sha256_hex(text.encode("utf-8"))


