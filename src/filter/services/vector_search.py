"""Этап 1. Доступ только из операторского CLI."""
from src.common.db import Database
from src.filter.adapters.e5 import E5
from src.filter.domain.chunking import spans
from src.filter.repositories import vectors

THRESHOLD = 0.80


def reindex(db: Database, model: E5) -> int:
    with db.transaction(readonly=True) as conn:
        documents = vectors.documents(conn)
    prepared = []
    for version, body in documents:
        bounds = spans(body, model.offsets(body))
        embeddings = []
        for i in range(0, len(bounds), 16):
            texts = [body[a:b] for a, b in bounds[i:i + 16]]
            embeddings.extend(model.passages(texts))
        prepared.append((version, body, bounds, embeddings))
    with db.transaction() as conn:
        for item in prepared:
            vectors.replace(conn, *item)
    return sum(len(bounds) for _, _, bounds, _ in prepared)


def search(db: Database, model: E5, question: str,
           threshold: float = THRESHOLD) -> list[vectors.Candidate]:
    if not 0 <= threshold <= 1:
        raise ValueError("Порог должен быть от 0 до 1")
    query = model.query(question)
    with db.transaction(readonly=True) as conn:
        hits = vectors.nearest(conn, query, threshold)
    # На слабом совпадении почти равные оценки разных документов неоднозначны.
    if hits and hits[0].similarity < threshold + 0.03:
        for other in hits[1:]:
            if (other.document_version_id != hits[0].document_version_id
                    and hits[0].similarity - other.similarity < 0.01):
                return []
    return hits
