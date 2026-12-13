"""Атомарная публикация проверенного дополнения к исходному учебному стенду."""
from datetime import UTC, datetime
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from psycopg.types.json import Jsonb
from src.common.canonical import canonical_hash, sha256_hex
from src.common.db import Database
from src.common.errors import ValidationFailed
from src.filter.domain.admission import TurnSnapshot, admit
from src.filter.domain.manifest import Chunk, ChunkKey, parse_claims
from src.filter.domain.policy import PolicySnapshot
from src.filter.repositories.snapshot import (
    load_facts,
    load_graph_version,
    load_manifests,
    load_policy,
    load_topics,
)

from scripts.bootstrap import (
    FIXTURES,
    Summary,
    _document_uuid,
    _import_documents,
    _insert_facts,
    _read,
    _upsert_sources,
    _upsert_topics,
)

PACKAGE = "9dc55d07a851723024e4c57d767ff2f71e75ad8c31bf5bb40633cd79b691fea2"
GRAPH = uuid5(NAMESPACE_URL, "graph:demo:" + PACKAGE)


def _extend_policy(conn, topics, now):
    """Дополняет правила для демонстрационных тем с проверкой конфликтов предикатов."""
    current = load_policy(conn)
    specs = current.specs()
    required = [t["topic_id"] for t in topics]
    additions = {
        name: dict(datatype="string", functional=True,
                   required_for_topics=required if name != "permission" else [])
        for name in ("department", "condition", "permission")
    }
    additions["device_limit"] = dict(datatype="integer", functional=True, unit="piece",
                                     required_for_topics=[], min_value=1)
    if specs.keys() & additions.keys():
        raise ValidationFailed("Предикаты дополнения уже заняты")
    specs.update(additions)
    deadline = specs["deadline_days"]["required_for_topics"]
    deadline.extend(topic for topic in required if topic not in deadline)
    policy = PolicySnapshot.create(dict(phrases=current.phrases, markers=current.markers,
                                        n=current.n, t_seconds=current.t_seconds,
                                        predicate_specs=specs))
    conn.execute("UPDATE policy_versions SET active=false WHERE active")
    conn.execute(
        "INSERT INTO policy_versions (version_id, created_at, phrases, output_markers, "
        "n, t_seconds, predicate_specs, content_hash, active) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,true)",
        (uuid4(), now, Jsonb(list(policy.phrases)), Jsonb(list(policy.markers)),
         policy.n, policy.t_seconds, Jsonb(policy.specs()), policy.content_hash()))


def _verify(conn, corpus, now):
    """Сравнивает опубликованные факты с ожидаемыми и проверяет документы до фиксации."""
    policy = load_policy(conn)
    topics = frozenset(t.topic_id for t in load_topics(conn) if t.active)
    manifests = load_manifests(conn, tuple(s["source_id"] for s in corpus["sources"]))
    facts = load_facts(conn, GRAPH, now)
    base = _read("corpus.json", FIXTURES)
    expected = {
        (_document_uuid(d["source_id"], d["document_id"], d["version_id"]),
         d["source_id"], c["subject"], c["scope"], c["predicate"], c["value"], c.get("unit"))
        for d in corpus["documents"] + base["documents"] for c in d["claims"]
    }
    actual = {(UUID(f.document_version_id), f.source_id, f.subject, f.scope,
               f.predicate, f.value, f.unit) for f in facts}
    if len(facts) != len(expected) or actual != expected:
        raise ValidationFailed("Состав или происхождение фактов не совпадает с комплектом")
    chunks = []
    for doc in corpus["documents"] + base["documents"]:
        key = ChunkKey(doc["source_id"], doc["document_id"], doc["version_id"])
        row = conn.execute(
            "SELECT source_id, document_id, version_id, topic_id, title, body, claims, "
            "claimed_hash FROM documents WHERE document_version_id=%s",
            (_document_uuid(key.source, key.document, key.version),)).fetchone()
        digest = sha256_hex(doc["body"].encode())
        if row != (key.source, key.document, key.version, doc["topic_id"], doc["title"],
                   doc["body"], doc["claims"], digest) or doc.get("sha256", digest) != digest:
            raise ValidationFailed("Версия не совпадает с утверждённым комплектом")
        if doc["topic_id"] not in topics:
            raise ValidationFailed("Тема недоступна")
        chunks.append(Chunk(key, doc["body"], digest, parse_claims(doc["claims"]),
                            topic_id=doc["topic_id"]))
    manifests.update(load_manifests(conn, ("hr",)))
    admit(uuid4(), TurnSnapshot(policy, "other", manifests, tuple(chunks), facts,
                                GRAPH, {}, now, topics))


def approve(db: Database) -> int:
    """Проверяет отпечаток подготовленного набора и публикует его одной транзакцией.
    Возвращает число добавленных документов. Векторизация выполняется отдельно.
    """
    corpus = _read("demo41.json", FIXTURES)
    if canonical_hash(corpus) != PACKAGE:
        raise ValidationFailed("Неизвестный комплект документов")
    summary = Summary()
    with db.transaction(isolation="SERIALIZABLE") as conn:
        now = datetime.now(UTC)
        old = load_graph_version(conn)
        if old == GRAPH:
            _verify(conn, corpus, now)
            return 0
        if old != uuid5(NAMESPACE_URL, "graph:fixtures:v1"):
            raise ValidationFailed("Требуется исходный граф учебного стенда")
        if load_manifests(conn, tuple(s["source_id"] for s in corpus["sources"])):
            raise ValidationFailed("Источник уже существует")
        if {t.topic_id for t in load_topics(conn)} & {t["topic_id"] for t in corpus["topics"]}:
            raise ValidationFailed("Тема уже существует")
        _upsert_topics(conn, corpus["topics"])
        _extend_policy(conn, corpus["topics"], now)
        grouped = _import_documents(conn, corpus, now, summary)
        if summary.documents != len(corpus["documents"]):
            raise ValidationFailed("Версия уже существует")
        _upsert_sources(conn, corpus, grouped, now, summary)
        # Сохраняем исходные факты и их происхождение в новом именованном срезе.
        conn.execute(
            "INSERT INTO knowledge_facts (fact_id, graph_version, subject, predicate, object, "
            "datatype, unit, scope, valid_from, valid_to, source_id, document_version_id, "
            "immutable_version) SELECT gen_random_uuid(), %s, subject, predicate, object, "
            "datatype, unit, scope, valid_from, valid_to, source_id, document_version_id, "
            "immutable_version FROM knowledge_facts WHERE graph_version=%s", (GRAPH, old))
        _insert_facts(conn, corpus, GRAPH, summary)
        _verify(conn, corpus, now)
        conn.execute("UPDATE graph_meta SET graph_version=%s, updated_at=%s", (GRAPH, now))
    return summary.documents


if __name__ == "__main__":
    from src.common.config import Settings

    database = Database(Settings.from_env().require_operator_db(), name="operator")
    database.open()
    try:
        print("Добавлено документов:", approve(database))
    finally:
        database.close()
