"""Индексация версий и диагностический поиск из команд оператора.
Связывает токенизатор и E5 с репозиторием pgvector. В чате результаты
извлекаются внутри согласованного снимка через repositories.snapshot.
"""
from uuid import UUID

from src.common.db import Database
from src.filter.adapters.e5 import E5
from src.filter.domain.chunking import spans
from src.filter.repositories import documents as records
from src.filter.repositories import vectors
from src.filter.repositories.vectors import THRESHOLD


def reindex(db: Database, model: E5) -> int:
    """Загружает исходные версии для полной замены индекса без изменения их содержания."""
    with db.transaction(readonly=True) as conn:
        documents = vectors.documents(conn)
    return index_versions(db, model, documents)


def index_versions(db: Database, model: E5, documents, *, actor: UUID | None = None) -> int:
    """Готовит фрагменты и векторы до транзакции записи, возвращает число фрагментов.
    При ошибке подготовки предыдущий индекс остаётся доступен.
    """
    prepared = [prepare_index(model, version, body) for version, body in documents]
    # Пересекающиеся наборы версий всегда захватывают блокировки в одном порядке.
    prepared.sort(key=lambda item: item[0])
    with db.transaction() as conn:
        for item in prepared:
            if actor is None:
                vectors.replace(conn, *item)
            else:
                vectors.replace(conn, *item, actor=actor)
                records.audit_document(conn, item[0], "document.index", {"chunks": len(item[2])}, actor=actor)
    return sum(len(bounds) for _, _, bounds, _ in prepared)


def prepare_index(model: E5, version, body: str):
    """Готовит данные для замены индекса без удержания транзакции БД."""
    bounds = spans(body, model.offsets(body))
    embeddings = []
    for i in range(0, len(bounds), 16):
        texts = [body[a:b] for a, b in bounds[i:i + 16]]
        embeddings.extend(model.passages(texts))
    return version, body, bounds, embeddings


def search(db: Database, model: E5, question: str,
           threshold: float = THRESHOLD) -> list[vectors.Candidate]:
    """Выполняет операторский поиск с явным порогом. Результат ещё не прошёл допуск."""
    if not 0 <= threshold <= 1:
        raise ValueError("Порог должен быть от 0 до 1")
    query = model.query(question)
    with db.transaction(readonly=True) as conn:
        return vectors.retrieve(conn, query, threshold)
