"""Чтение документов для проверки доверия."""
from uuid import UUID

from psycopg import Connection
from psycopg.rows import dict_row


def active_topic(conn: Connection, topic: str) -> bool:
    """Проверяет доступность темы перед индексацией."""
    return conn.execute("SELECT 1 FROM topics WHERE topic_id=%s AND active", (topic,)).fetchone() is not None


def load_document(conn: Connection, version: UUID) -> dict | None:
    """Читает поля версии для сверки с манифестом."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT document_id,version_id,source_id,topic_id,title,body,claimed_hash,claims "
                    "FROM documents WHERE document_version_id=%s", (version,))
        return cur.fetchone()
