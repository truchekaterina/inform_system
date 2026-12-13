"""Оператор сверяет точную версию и вручную заданные утверждения с активным графом."""
from datetime import UTC, datetime
from uuid import UUID, uuid4

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from src.common.canonical import canonical_hash, sha256_hex
from src.common.db import Database
from src.filter.adapters.document_text import ImportFailure
from src.filter.domain.admission import TurnSnapshot, admit
from src.filter.domain.manifest import Chunk, ChunkKey
from src.filter.repositories.snapshot import (
    _claims,
    load_facts,
    load_graph_version,
    load_policy,
    load_topics,
    parse_manifest,
)


def _document(conn, version: UUID):
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT document_id,version_id,source_id,topic_id,title,body,claimed_hash,claims "
                    "FROM documents WHERE document_version_id=%s", (version,))
        doc = cur.fetchone()
    if not doc or sha256_hex(doc["body"].encode()) != doc["claimed_hash"]:
        raise ImportFailure("Версия не найдена или хеш текста не совпадает.")
    return doc


def inspect_document(db: Database, version: UUID) -> dict:
    with db.transaction(readonly=True, isolation="REPEATABLE READ") as conn:
        doc = _document(conn, version)
        count = conn.execute("SELECT count(*) FROM document_chunks WHERE document_version_id=%s",
                             (version,)).fetchone()[0]
        registered = conn.execute(
            "SELECT EXISTS(SELECT 1 FROM sources WHERE source_id=%s AND manifest->'documents' @> %s)",
            (doc["source_id"], Jsonb([{k: doc[k] for k in ("document_id", "version_id")}]))).fetchone()[0]
        return {"fingerprint": canonical_hash(doc), "chunks": count, "in_manifest": registered,
                **{k: v for k, v in doc.items() if k != "body"}}


def index_document(db: Database, version: UUID, model) -> int:
    from src.filter.services.vector_search import index_versions

    with db.transaction(readonly=True) as conn:
        doc = _document(conn, version)
    return index_versions(db, model, [(version, doc["body"])])


def approve_document(db: Database, version: UUID, fingerprint: str) -> str:
    with db.transaction(isolation="SERIALIZABLE") as conn:
        doc = _document(conn, version)
        if not doc["claims"] or canonical_hash(doc) != fingerprint:
            raise ImportFailure("Нет утверждений или не совпадает отпечаток проверенной версии.")
        source = doc["source_id"]
        key = ChunkKey(source, doc["document_id"], doc["version_id"])
        row = conn.execute("SELECT manifest,manifest_version,manifest_hash FROM sources "
                           "WHERE source_id=%s AND active FOR UPDATE", (source,)).fetchone()
        if not row:
            raise ImportFailure("Источник недоступен.")
        raw, old, digest = row
        manifest = parse_manifest(source, raw, old, digest, True)
        if manifest.entry(key.document, key.version):
            raise ImportFailure("Версия уже зарегистрирована.")
        now = datetime.now(UTC)
        topic = doc["topic_id"]
        topics = load_topics(conn)
        if not any(t.active and t.topic_id == topic for t in topics):
            raise ImportFailure("Тема отключена.")
        claims = _claims(doc["claims"])
        if len({c.scope for c in claims}) != 1:
            raise ImportFailure("Требуется единая область утверждений.")
        entry = dict(document_id=key.document, version_id=key.version, claims=doc["claims"],
                     content_sha256=doc["claimed_hash"], state="active", valid_from=now.isoformat(),
                     valid_to=None, scope=claims[0].scope)
        new = uuid4()
        updated = dict(raw, version=str(new), documents=[*raw["documents"], entry])
        checksum = canonical_hash(updated)
        checked = parse_manifest(source, updated, new, checksum, True)
        graph = load_graph_version(conn)
        chunk = Chunk(key, doc["body"], doc["claimed_hash"], claims, topic_id=topic)
        snapshot = TurnSnapshot(load_policy(conn), topic, {source: checked}, (chunk,),
                                load_facts(conn, graph, now), graph, {source: new}, now,
                                frozenset(t.topic_id for t in topics))
        admit(uuid4(), snapshot)
        conn.execute("UPDATE sources SET manifest=%s,manifest_version=%s,manifest_hash=%s,"
                     "updated_at=%s WHERE source_id=%s", (Jsonb(updated), new, checksum, now, source))
        conn.execute("INSERT INTO audit_events (audit_id,created_at,actor_type,action,target_id,"
                     "outcome,details) VALUES (%s,%s,'operator','document.approve',%s,'success',%s)",
                     (uuid4(), now, str(version), Jsonb({"previous": raw, "version": str(old),
                      "hash": digest, "approved": str(new), "graph": str(graph)})))
    return str(new)
