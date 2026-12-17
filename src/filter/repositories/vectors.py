"""Запись и точный поиск фрагментов в PostgreSQL с pgvector.
Отбирает совместимые векторы по сходству. Подлинность найденного текста
проверяется позднее по версии документа и manifest.
"""
from hashlib import sha256
from uuid import UUID

from psycopg import Connection

from src.filter.adapters.embedding import identity, validate
from src.filter.adapters.embedding import threshold as mode_threshold
from src.filter.domain.chunking import Candidate, fragment_id
from src.filter.domain.limits import TOP_K

WEAK_MATCH_MARGIN = 0.03
AMBIGUITY_GAP = 0.01


def version_ids(conn: Connection, after: UUID | None) -> list[UUID]:
    """Постраничный обход по неизменяемому ключу без чтения текстов."""
    rows = conn.execute(
        "SELECT document_version_id FROM documents WHERE %s::uuid IS NULL OR document_version_id > %s "
        "ORDER BY document_version_id LIMIT 64", (after, after))
    return [row[0] for row in rows]


def lock_index(conn: Connection, version: UUID) -> None:
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (str(version),))


def discard(conn: Connection, version: UUID) -> None:
    conn.execute("DELETE FROM document_chunks WHERE document_version_id = %s", (version,))


def replace(conn: Connection, version: UUID, body: str, bounds: list[tuple[int, int]],
            vectors: list[list[float]]) -> None:
    """Заменяет индекс одной версии в текущей транзакции.
    Пустая разбивка, неверный вектор или изменение оригинала прерывают замену.
    """
    if not bounds:
        raise ValueError("Пустой индекс")
    rows = []
    model, revision = identity()
    for i, ((start, end), vector) in enumerate(zip(bounds, vectors, strict=True)):
        text = body[start:end]
        digest = sha256(text.encode()).hexdigest()
        rows.append((fragment_id(version, i, start, digest), version, i, start, end,
                     text, digest, str(validate(vector)), model, revision))
    # За время расчёта векторов данные могли измениться. Под блокировкой версии
    # повторно сверяем текст. При ошибке вставки откат вернёт прежние строки.
    lock_index(conn, version)
    current = conn.execute("SELECT body FROM documents WHERE document_version_id = %s",
                           (version,)).fetchone()
    if current != (body,):
        raise ValueError("Версия изменилась во время индексации")
    discard(conn, version)
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO document_chunks (chunk_id, document_version_id, ordinal, start_char, "
            "end_char, body, chunk_hash, embedding, model_id, model_revision) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s::vector,%s,%s)", rows)


def nearest(conn: Connection, vector: list[float], threshold: float) -> list[Candidate]:
    """Возвращает до трёх кандидатов одной ревизии кодировщика выше порога или на его границе.
    Оператор pgvector <=> даёт косинусное расстояние. Вычитание из единицы
    превращает его в сходство. Версия и номер разрешают равенство оценок.
    """
    model, revision = identity()
    rows = conn.execute(
        "WITH ranked AS (SELECT chunk_id, document_version_id, ordinal, start_char, "
        "end_char, body, chunk_hash, 1 - (embedding <=> %s::vector) AS similarity "
        "FROM document_chunks WHERE model_id = %s AND model_revision = %s) "
        "SELECT * FROM ranked WHERE similarity >= %s "
        "ORDER BY similarity DESC, document_version_id, ordinal LIMIT %s",
        (str(validate(vector)), model, revision, threshold, TOP_K))
    return [Candidate(*row) for row in rows]


def retrieve(conn: Connection, query: list[float],
             threshold: float | None = None) -> list[Candidate]:
    """Отбрасывает неоднозначную слабую выдачу. Доверие проверяется после поиска."""
    if threshold is None:
        threshold = mode_threshold()
    hits = nearest(conn, query, threshold)
    # На слабом совпадении почти равные оценки разных документов неоднозначны.
    if hits and hits[0].similarity < threshold + WEAK_MATCH_MARGIN:
        for other in hits[1:]:
            if (other.document_version_id != hits[0].document_version_id
                    and hits[0].similarity - other.similarity < AMBIGUITY_GAP):
                return []
    return hits
