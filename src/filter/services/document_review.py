"""Проверка, индексация и явное утверждение версии оператором.
Сервис сверяет отпечаток просмотренной записи и проверяет утверждения
на действующем графе до изменения manifest источника.
"""
from datetime import UTC, datetime
from uuid import UUID, uuid4

from src.common.canonical import canonical_hash, sha256_hex
from src.common.db import Database
from src.filter.adapters.document_text import ImportFailure
from src.filter.domain.admission import TurnSnapshot, admit
from src.filter.domain.manifest import Chunk, ChunkKey, parse_claims
from src.filter.repositories import documents
from src.filter.repositories.catalog import catalog
from src.filter.repositories.snapshot import (
    load_facts,
    load_graph_version,
    load_policy,
    load_topics,
    parse_manifest,
)


def _document(conn, version: UUID):
    """Загружает точную версию и отказывает при расхождении хеша с сохранённым текстом."""
    doc = documents.load_document(conn, version)
    if not doc or sha256_hex(doc["body"].encode()) != doc["claimed_hash"]:
        raise ImportFailure("Версия не найдена или хеш текста не совпадает.")
    return doc


def inspect_document(db: Database, version: UUID) -> dict:
    """Возвращает метаданные и отпечаток проверяемой записи без публикации текста."""
    with db.transaction(readonly=True, isolation="REPEATABLE READ") as conn:
        doc = _document(conn, version)
        count = documents.chunk_count(conn, version)
        registered = documents.in_manifest(conn, doc)
        return {"fingerprint": canonical_hash(doc), "chunks": count, "in_manifest": registered,
                **{k: v for k, v in doc.items() if k != "body"}}


def index_document(db: Database, version: UUID, model, *, actor: UUID | None = None) -> int:
    """Передаёт сверенный текст в индексатор после закрытия транзакции чтения."""
    from src.filter.services.vector_search import index_versions

    with db.transaction(readonly=True) as conn:
        doc = _document(conn, version)
        if actor and not any(row["document_version_id"] == version and row["trusted"]
                             for row in catalog(conn)["documents"]):
            raise ImportFailure("Сначала утвердите версию.")
    return index_versions(db, model, [(version, doc["body"])], actor=actor)


def check_document(db: Database, version: UUID) -> str:
    """Та же проверка, что при публикации. Предпросмотр не меняет источник."""
    return _review(db, version, None, None)


def approve_document(db: Database, version: UUID, fingerprint: str, *, actor: UUID | None = None) -> str:
    if not fingerprint:
        raise ImportFailure("Нужен отпечаток проверенной версии.")
    return _review(db, version, fingerprint, actor)


def _review(db: Database, version: UUID, fingerprint: str | None, actor: UUID | None) -> str:
    """Утверждает именно ту запись, отпечаток которой подтвердил оператор.
    Проверяет кандидат manifest по текущей политике и графу. При ошибке
    действующая версия источника и аудит остаются без изменений.
    """
    with db.transaction(isolation="SERIALIZABLE") as conn:
        doc = _document(conn, version)
        if not doc["claims"] or (fingerprint is not None and canonical_hash(doc) != fingerprint):
            raise ImportFailure("Нет утверждений или не совпадает отпечаток проверенной версии.")
        source = doc["source_id"]
        key = ChunkKey(source, doc["document_id"], doc["version_id"])
        # Блокируем источник до завершения записи, чтобы параллельное утверждение
        # не затёрло добавленные другим оператором версии.
        row = documents.lock_manifest(conn, source)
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
        claims = parse_claims(doc["claims"])
        if len({c.scope for c in claims}) != 1:
            raise ImportFailure("Требуется единая область утверждений.")
        entry = dict(document_id=key.document, version_id=key.version, claims=doc["claims"],
                     content_sha256=doc["claimed_hash"], state="active", valid_from=now.isoformat(),
                     valid_to=None, scope=claims[0].scope)
        new = uuid4()
        updated = dict(raw, version=str(new), documents=[*raw["documents"], entry])
        checksum = canonical_hash(updated)
        # Проверяем предполагаемое состояние до публикации. Для проверки берём
        # весь текст, поэтому решение не зависит от позиции документа в поиске.
        checked = parse_manifest(source, updated, new, checksum, True)
        graph = load_graph_version(conn)
        chunk = Chunk(key, doc["body"], doc["claimed_hash"], claims, topic_id=topic)
        snapshot = TurnSnapshot(load_policy(conn), topic, {source: checked}, (chunk,),
                                load_facts(conn, graph, now), graph, {source: new}, now,
                                frozenset(t.topic_id for t in topics))
        # Применяем те же доменные проверки, что в чате, без вызова генератора.
        # Разрешение внешней передачи этим действием не выдаётся.
        admit(uuid4(), snapshot)
        if fingerprint is None:
            return canonical_hash(doc)
        documents.update_manifest(conn, source, updated, new, checksum, now)
        documents.audit_document(conn, version, "document.approve", {
            "previous": raw, "version": str(old), "hash": digest,
            "approved": str(new), "graph": str(graph),
        }, now, actor=actor)
    return str(new)
