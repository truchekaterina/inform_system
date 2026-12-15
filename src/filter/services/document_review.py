"""Проверка, индексация и явное утверждение версии оператором.
Сервис сверяет отпечаток просмотренной записи и проверяет утверждения
на действующем графе до изменения manifest источника.
"""
import re
from datetime import datetime
from uuid import UUID, uuid4

from src.common.canonical import canonical_hash, sha256_hex
from src.common.clock import utcnow
from src.common.db import Database
from src.common.errors import NotFound
from src.filter.adapters.document_text import ImportFailure
from src.filter.domain.admission import TurnSnapshot, admit
from src.filter.domain.knowledge import FACT_NAMES, Fact, required_predicates
from src.filter.domain.manifest import Chunk, ChunkKey, SnapshotError, parse_claims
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


def _claim(fact: Fact) -> dict:
    return dict(subject=fact.subject, predicate=fact.predicate, value=fact.value,
                unit=fact.unit, scope=fact.scope)


def selected_claims(facts: tuple[Fact, ...], ids: list[str]) -> list[dict]:
    claims = [_claim(f) for f in facts if f.fact_id in ids]
    if len(claims) != len(ids):
        raise ImportFailure("Выберите действующие факты без повторов.")
    return claims


def _fingerprint(doc: dict, facts: tuple[Fact, ...]) -> str:
    # Не подменяем просмотренные значения при смене графа.
    return canonical_hash([doc, [[f.fact_id, str(f.graph_version), _claim(f)] for f in facts]])


def document_card(db: Database, version: UUID) -> dict:
    """Историю ограничиваем одним документом источника, включая занятые номера черновиков."""
    with db.transaction(readonly=True, isolation="REPEATABLE READ") as conn:
        rows = catalog(conn)["documents"]
        doc = next((r for r in rows if r["document_version_id"] == version), None)
        if not doc:
            raise NotFound("Версия документа не найдена")
        history = [r for r in rows if r["source_id"] == doc["source_id"]
                   and r["document_id"] == doc["document_id"]]
        numbers = [int(r["version_id"][1:]) for r in history if re.fullmatch(r"v[0-9]{1,30}", r["version_id"])]
        result = dict(doc=doc, history=sorted(history, key=lambda r: r["registered_at"], reverse=True),
                      topics=load_topics(conn), next_version=f"v{max(numbers, default=0) + 1}")
        if doc["trust"] == "Ожидает утверждения":
            try:
                result.update(_review_form(conn, version))
            except ImportFailure as exc:
                result["review_error"] = str(exc)
            except (SnapshotError, ValueError):
                result["review_error"] = "Не удалось проверить граф или политику."
        return result


def _review_form(conn, version: UUID) -> dict:
    doc = _document(conn, version)
    facts = load_facts(conn, load_graph_version(conn), utcnow())
    required = required_predicates(load_policy(conn).predicates, doc["topic_id"])
    return dict(facts=sorted(facts, key=lambda f: (f.predicate not in required, f.subject, f.predicate)),
                subjects={t.topic_id: t.name for t in load_topics(conn)},
                required=sorted(required), fingerprint=_fingerprint(doc, facts))


def check_document(db: Database, version: UUID) -> str:
    """Та же проверка, что при публикации. Предпросмотр не меняет источник."""
    return _review(db, version, None, None)


def approve_document(db: Database, version: UUID, fingerprint: str, *, actor: UUID | None = None,
                     facts: list[str] | None = None, replaces: str | None = None) -> str:
    if not fingerprint:
        raise ImportFailure("Нужен отпечаток проверенной версии.")
    return _review(db, version, fingerprint, actor, facts, replaces)


def _previous_entries(manifest, entries: list[dict], entry: dict, replaces: str | None,
                      actor: UUID | None, now: datetime) -> list[dict]:
    """Закрываем срок только явно выбранной действующей редакции в той же области."""
    document = entry["document_id"]
    previous = next((e for e in manifest.entries.values() if e.document_id == document
                     and e.scope == entry["scope"] and e.is_current(now)), None)
    if replaces is None:
        if previous:
            raise ImportFailure("Подтвердите замену действующей редакции в карточке документа.")
        return entries
    if not actor or not previous or previous.version_id != replaces:
        raise ImportFailure("Действующая редакция изменилась. Обновите карточку и повторите сверку.")
    return [dict(e, state="superseded", valid_to=now.isoformat())
            if e["document_id"] == document and e["version_id"] == replaces else e for e in entries]


def _review(db: Database, version: UUID, fingerprint: str | None, actor: UUID | None,
            ids: list[str] | None = None, replaces: str | None = None) -> str:
    """Утверждает именно ту запись, отпечаток которой подтвердил оператор.
    Проверяет кандидат manifest по текущей политике и графу. При ошибке
    действующая версия источника и аудит остаются без изменений.
    """
    with db.transaction(isolation="SERIALIZABLE") as conn:
        doc = _document(conn, version)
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
        now = utcnow()
        topic = doc["topic_id"]
        topics = load_topics(conn)
        if not any(t.active and t.topic_id == topic for t in topics):
            raise ImportFailure("Тема отключена.")
        graph = load_graph_version(conn)
        facts = load_facts(conn, graph, now)
        policy = load_policy(conn)
        expected = canonical_hash(doc) if ids is None else _fingerprint(doc, facts)
        if fingerprint is not None and expected != fingerprint:
            raise ImportFailure("Версия или факты изменились. Обновите карточку и повторите сверку.")
        if ids is not None:
            doc["claims"] = selected_claims(facts, ids)
        missing = required_predicates(policy.predicates, topic) - {c["predicate"] for c in doc["claims"]}
        if missing:
            name = next(t.name for t in topics if t.topic_id == topic)
            fields = ", ".join(FACT_NAMES.get(k, k).lower() for k in sorted(missing))
            raise ImportFailure(f"Для темы «{name}» нужно указать {fields}.")
        if not doc["claims"]:
            raise ImportFailure("Сверьте и выберите хотя бы один факт.")
        claims = parse_claims(doc["claims"])
        if len({c.scope for c in claims}) != 1:
            raise ImportFailure("Требуется единая область утверждений.")
        entry = dict(document_id=key.document, version_id=key.version, claims=doc["claims"],
                     content_sha256=doc["claimed_hash"], state="active", valid_from=now.isoformat(),
                     valid_to=None, scope=claims[0].scope)
        new = uuid4()
        entries = _previous_entries(manifest, raw["documents"], entry, replaces, actor, now)
        updated = dict(raw, version=str(new), documents=[*entries, entry])
        checksum = canonical_hash(updated)
        # Проверяем предполагаемое состояние до публикации. Для проверки берём
        # весь текст, поэтому решение не зависит от позиции документа в поиске.
        checked = parse_manifest(source, updated, new, checksum, True)
        chunk = Chunk(key, doc["body"], doc["claimed_hash"], claims, topic_id=topic)
        snapshot = TurnSnapshot(policy, topic, {source: checked}, (chunk,),
                                facts, graph, {source: new}, now,
                                frozenset(t.topic_id for t in topics))
        # Применяем те же доменные проверки, что в чате, без вызова генератора.
        # Разрешение внешней передачи этим действием не выдаётся.
        admit(uuid4(), snapshot)
        if fingerprint is None:
            return canonical_hash(doc)
        if ids is not None and (not actor or not documents.set_draft_claims(conn, actor, version, doc["claims"])):
            raise ImportFailure("Изменить факты можно только у черновика.")
        documents.update_manifest(conn, source, updated, new, checksum, now)
        if replaces is not None:
            documents.retire_index(conn, actor, source, key.document, replaces)
        documents.audit_document(conn, version, "document.approve", {
            "previous": raw, "version": str(old), "hash": digest,
            "approved": str(new), "graph": str(graph),
        }, now, actor=actor)
    return str(new)
