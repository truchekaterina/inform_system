"""Точный поиск кандидатов без вынесения решения о доверии."""
from dataclasses import dataclass
from hashlib import sha256
from uuid import UUID, uuid5

from psycopg import Connection

from src.filter.adapters.e5 import MODEL, REVISION, validate


@dataclass(frozen=True)
class Candidate:
    chunk_id: UUID
    document_version_id: UUID
    ordinal: int
    start: int
    end: int
    body: str
    chunk_hash: str
    similarity: float


def documents(conn: Connection) -> list[tuple[UUID, str]]:
    return conn.execute(
        "SELECT document_version_id, body FROM documents ORDER BY document_version_id"
    ).fetchall()


def replace(conn: Connection, version: UUID, body: str, bounds: list[tuple[int, int]],
            vectors: list[list[float]]) -> None:
    if not bounds:
        raise ValueError("Пустой индекс")
    rows = []
    for i, ((start, end), vector) in enumerate(zip(bounds, vectors, strict=True)):
        text = body[start:end]
        digest = sha256(text.encode()).hexdigest()
        rows.append((uuid5(version, f"{i}:{start}:{digest}"), version, i, start, end,
                     text, digest, str(validate(vector)), MODEL, REVISION))
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (str(version),))
    current = conn.execute("SELECT body FROM documents WHERE document_version_id = %s",
                           (version,)).fetchone()
    if current != (body,):
        raise ValueError("Версия изменилась во время индексации")
    conn.execute("DELETE FROM document_chunks WHERE document_version_id = %s", (version,))
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO document_chunks (chunk_id, document_version_id, ordinal, start_char, "
            "end_char, body, chunk_hash, embedding, model_id, model_revision) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s::vector,%s,%s)", rows)


def nearest(conn: Connection, vector: list[float], threshold: float) -> list[Candidate]:
    rows = conn.execute(
        "WITH ranked AS (SELECT chunk_id, document_version_id, ordinal, start_char, "
        "end_char, body, chunk_hash, 1 - (embedding <=> %s::vector) AS similarity "
        "FROM document_chunks WHERE model_id = %s AND model_revision = %s) "
        "SELECT * FROM ranked WHERE similarity >= %s "
        "ORDER BY similarity DESC, document_version_id, ordinal LIMIT 3",
        (str(validate(vector)), MODEL, REVISION, threshold))
    return [Candidate(*row) for row in rows]
