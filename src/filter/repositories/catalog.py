"""Снимок метаданных для администратора. Не заменяет допуск в чате."""
from datetime import UTC, datetime

from psycopg import Connection
from psycopg.rows import dict_row

from src.filter.adapters.e5 import DIMENSIONS, MODEL, REVISION
from src.filter.domain.external_transfer import DEMO_CORPUS
from src.filter.domain.manifest import ChunkKey, SnapshotError, parse_claims
from src.filter.repositories.snapshot import parse_manifest


def _describe(row, manifest, now):
    """Сопоставляет версию с manifest и независимо вычисляет готовность индекса.
    Для допуска в чате дополнительно нужны проверка фрагментов, графа и политики.
    """
    key = ChunkKey(row["source_id"], row["document_id"], row["version_id"])
    entry = manifest.entry(key.document, key.version) if manifest else None
    digest = row.pop("actual_hash")
    permission = DEMO_CORPUS.get(key)
    row["external"] = bool(permission and digest in permission[0])
    row["current"] = bool(entry and entry.is_current(now))
    row["valid_from"] = entry.valid_from if entry else None
    row["valid_to"] = entry.valid_to if entry else None
    if not manifest:
        status = "Ошибка источника"
    elif not manifest.active:
        status = "Источник отключён"
    elif not entry or entry.state == "draft":
        status = "Ожидает утверждения"
    elif entry.state == "revoked":
        status = "Отозвана"
    elif entry.state == "superseded":
        status = "Заменена"
    elif not row["current"]:
        status = "Вне срока действия"
    elif (entry.content_sha256 != digest or digest != row["claimed_hash"]
          or entry.claims != parse_claims(row["claims"])):
        status = "Ошибка целостности"
    else:
        status = "Доверенная"
    row["trust"] = status
    row["trusted"] = status == "Доверенная"
    row["indexed"] = bool(row.pop("consistent") and row["model_id"] == MODEL
                          and row["model_revision"] == REVISION and row["dimensions"] == DIMENSIONS)
    if row["indexed"]:
        row["index_status"] = "Готов"
    elif row["chunk_count"]:
        row["index_status"] = "Проверить индекс"
    else:
        row["index_status"] = "Ожидает обработки"


def catalog(conn: Connection) -> dict:
    """Собирает строки версий и сводку из одного снимка для страниц администратора."""
    now = datetime.now(UTC)
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT source_id,name,active,updated_at,manifest_version,manifest_hash,"
                    "manifest FROM sources ORDER BY name,source_id")
        sources = cur.fetchall()
        cur.execute(
            "SELECT d.document_version_id,d.document_id,d.version_id,d.source_id,d.title,"
            "d.topic_id,t.name AS topic_name,coalesce(s.name,d.source_id) AS source_name,"
            "d.claimed_hash,d.claims,encode(sha256(convert_to(d.body,'UTF8')),'hex') AS actual_hash,"
            "d.indexed_at AS registered_at,i.vectorized_at,coalesce(i.chunk_count,0) AS chunk_count,"
            "i.model_id,i.model_revision,i.dimensions,i.consistent "
            "FROM documents d JOIN topics t USING(topic_id) LEFT JOIN sources s USING(source_id) "
            "LEFT JOIN document_index_summary i USING(document_version_id) "
            "ORDER BY d.title,d.source_id,d.document_id,d.indexed_at DESC,d.version_id")
        rows = cur.fetchall()
    manifests = {}
    for source in sources:
        sid = source["source_id"]
        raw = source.pop("manifest")
        try:
            manifests[sid] = parse_manifest(sid, raw, source["manifest_version"],
                                            source["manifest_hash"], source["active"])
        except SnapshotError:
            source["manifest_ok"] = False
        else:
            source["manifest_ok"] = True
    for row in rows:
        _describe(row, manifests.get(row["source_id"]), now)
    for source in sources:
        related = [r for r in rows if r["source_id"] == source["source_id"]]
        source["documents"] = len({r["document_id"] for r in related})
        source["trusted"] = sum(r["trusted"] for r in related)

    # Одна пара источника и документа учитывается один раз на показатель.
    # Разные версии могут одновременно давать готовый и незавершённый индекс.
    def count(field=None, expected=True):
        return len({(r["source_id"], r["document_id"]) for r in rows if not field or r[field] == expected})

    stats = {"Документы": count(), "Темы": len({r["topic_id"] for r in rows}), "Источники": len(sources),
             "Действующие версии": sum(r["current"] for r in rows),
             "Фрагменты": sum(r["chunk_count"] for r in rows),
             "С индексом": count("indexed"),
             "В обработку": count("indexed", expected=False),
             "Доверенные": count("trusted")}
    return {"documents": rows, "sources": sources, "stats": stats}
