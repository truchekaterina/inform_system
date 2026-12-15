"""SQL-операции оператора над версиями, manifest и аудитом.
Принимают уже открытое соединение. Границы транзакции задаёт сервис,
чтобы проверки и зависимые записи выполнялись согласованно.
"""
from datetime import datetime
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from src.filter.domain.manifest import ChunkKey


def active_topic(conn: Connection, topic: str) -> bool:
    """Проверяет доступность темы на момент создания черновика."""
    return conn.execute("SELECT 1 FROM topics WHERE topic_id=%s AND active", (topic,)).fetchone() is not None


def insert_draft(conn: Connection, version: UUID, key: ChunkKey, topic: str, title: str,
                 body: str, claims: list, digest: str) -> bool:
    """Вставляет новую версию. При конфликте возвращает False и сохраняет старую запись."""
    added = conn.execute(
        "INSERT INTO documents (document_version_id, document_id, version_id, source_id, "
        "topic_id, title, body, claims, claimed_hash, indexed_at) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,now()) ON CONFLICT DO NOTHING",
        (version, key.document, key.version, key.source, topic, title, body, Jsonb(claims), digest))
    return added.rowcount == 1


def load_document(conn: Connection, version: UUID) -> dict | None:
    """Читает поля версии для сверки текста и вычисления операторского отпечатка."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT document_id,version_id,source_id,topic_id,title,body,claimed_hash,claims "
                    "FROM documents WHERE document_version_id=%s", (version,))
        return cur.fetchone()


def chunk_count(conn: Connection, version: UUID) -> int:
    """Считает строки индекса именно для выбранной версии."""
    return conn.execute("SELECT count(*) FROM document_chunks WHERE document_version_id=%s",
                        (version,)).fetchone()[0]


def in_manifest(conn: Connection, doc: dict) -> bool:
    """Проверяет наличие пары документа и версии в JSON источника без оценки срока действия."""
    entry = {k: doc[k] for k in ("document_id", "version_id")}
    return conn.execute(
        "SELECT EXISTS(SELECT 1 FROM sources WHERE source_id=%s AND manifest->'documents' @> %s)",
        (doc["source_id"], Jsonb([entry]))).fetchone()[0]


def lock_manifest(conn: Connection, source: str) -> tuple | None:
    """Удерживает блокировку строки активного источника до конца внешней транзакции."""
    return conn.execute("SELECT manifest,manifest_version,manifest_hash FROM sources "
                        "WHERE source_id=%s AND active FOR UPDATE", (source,)).fetchone()


def update_manifest(conn: Connection, source: str, payload: dict, version: UUID,
                    checksum: str, now: datetime) -> None:
    """Сохраняет новый manifest, номер и хеш в ранее заблокированной строке."""
    conn.execute("UPDATE sources SET manifest=%s,manifest_version=%s,manifest_hash=%s,"
                 "updated_at=%s WHERE source_id=%s", (Jsonb(payload), version, checksum, now, source))


def audit_document(conn: Connection, version: UUID, action: str, details: dict,
                   now: datetime | None = None, *, actor: UUID | None = None) -> None:
    """Записывает операторское действие в той же транзакции, что и изменение данных."""
    conn.execute(
        "INSERT INTO audit_events (audit_id,created_at,actor_id,actor_type,action,target_id,outcome,details) "
        "VALUES (%s,COALESCE(%s,now()),%s,%s,%s,%s,'success',%s)",
        (uuid4(), now, actor, "user" if actor else "operator", action, str(version), Jsonb(details)))


def set_draft_claims(conn: Connection, actor: UUID, version: UUID, claims: list) -> bool:
    return conn.execute("SELECT set_draft_claims(%s,%s,%s)",
                        (actor, version, Jsonb(claims))).fetchone()[0]


def retire_index(conn: Connection, actor: UUID, source: str, document: str, revision: str) -> None:
    """Убираем из поиска только заменённую редакцию в транзакции утверждения."""
    conn.execute("SELECT retire_superseded_index(%s,%s,%s,%s)", (actor, source, document, revision))
