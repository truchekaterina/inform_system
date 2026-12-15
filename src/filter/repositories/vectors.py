"""Запись и точный поиск фрагментов в PostgreSQL с pgvector.
Отбирает совместимые векторы по сходству. Подлинность найденного текста
проверяется позднее по версии документа и manifest.
"""
from hashlib import sha256
from uuid import UUID

from psycopg import Connection
from psycopg.types.json import Jsonb

from src.filter.adapters.e5 import MODEL, REVISION, validate
from src.filter.domain.chunking import Candidate, fragment_id

THRESHOLD = 0.80


def documents(conn: Connection) -> list[tuple[UUID, str]]:
    """Читает версии для переиндексации независимо от статуса доверия."""
    return conn.execute(
        "SELECT document_version_id, body FROM documents ORDER BY document_version_id"
    ).fetchall()


def replace(conn: Connection, version: UUID, body: str, bounds: list[tuple[int, int]],
            vectors: list[list[float]], *, actor: UUID | None = None) -> None:
    """Заменяет индекс одной версии в текущей транзакции.
    Пустая разбивка, неверный вектор или изменение оригинала прерывают замену.
    """
    if not bounds:
        raise ValueError("Пустой индекс")
    rows = []
    for i, ((start, end), vector) in enumerate(zip(bounds, vectors, strict=True)):
        text = body[start:end]
        digest = sha256(text.encode()).hexdigest()
        rows.append((fragment_id(version, i, start, digest), version, i, start, end,
                     text, digest, str(validate(vector)), MODEL, REVISION))
    # За время расчёта векторов данные могли измениться. Под блокировкой версии
    # повторно сверяем текст. При ошибке вставки откат вернёт прежние строки.
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (str(version),))
    current = conn.execute("SELECT body FROM documents WHERE document_version_id = %s",
                           (version,)).fetchone()
    if current != (body,):
        raise ValueError("Версия изменилась во время индексации")
    if actor is not None:
        # Не передаём тело или идентификатор другой версии в отдельных строках.
        parts = [(str(row[0]), *row[2:5], *row[6:]) for row in rows]
        conn.execute("SELECT replace_approved_chunks(%s,%s,%s)", (actor, version, Jsonb(parts)))
        return
    conn.execute("DELETE FROM document_chunks WHERE document_version_id = %s", (version,))
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO document_chunks (chunk_id, document_version_id, ordinal, start_char, "
            "end_char, body, chunk_hash, embedding, model_id, model_revision) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s::vector,%s,%s)", rows)


def nearest(conn: Connection, vector: list[float], threshold: float) -> list[Candidate]:
    """Возвращает до трёх кандидатов одной ревизии E5 выше порога или на его границе.
    Оператор pgvector <=> даёт косинусное расстояние. Вычитание из единицы
    превращает его в сходство. Версия и номер разрешают равенство оценок.
    """
    rows = conn.execute(
        "WITH ranked AS (SELECT chunk_id, document_version_id, ordinal, start_char, "
        "end_char, body, chunk_hash, 1 - (embedding <=> %s::vector) AS similarity "
        "FROM document_chunks WHERE model_id = %s AND model_revision = %s) "
        "SELECT * FROM ranked WHERE similarity >= %s "
        "ORDER BY similarity DESC, document_version_id, ordinal LIMIT 3",
        (str(validate(vector)), MODEL, REVISION, threshold))
    return [Candidate(*row) for row in rows]


def retrieve(conn: Connection, query: list[float], threshold: float = THRESHOLD) -> list[Candidate]:
    """Отбрасывает неоднозначную слабую выдачу. Доверие проверяется после поиска."""
    hits = nearest(conn, query, threshold)
    # На слабом совпадении почти равные оценки разных документов неоднозначны.
    if hits and hits[0].similarity < threshold + 0.03:
        for other in hits[1:]:
            if (other.document_version_id != hits[0].document_version_id
                    and hits[0].similarity - other.similarity < 0.01):
                return []
    return hits
