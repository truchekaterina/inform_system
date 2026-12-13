"""Индексация версий и диагностический поиск из команд оператора.
Связывает токенизатор и E5 с репозиторием pgvector. В чате результаты
извлекаются внутри согласованного снимка через repositories.snapshot.
"""
from src.common.db import Database
from src.filter.adapters.e5 import E5
from src.filter.domain.chunking import spans
from src.filter.repositories import vectors
from src.filter.repositories.vectors import THRESHOLD


def reindex(db: Database, model: E5) -> int:
    """Загружает исходные версии для полной замены индекса без изменения их содержания."""
    with db.transaction(readonly=True) as conn:
        documents = vectors.documents(conn)
    return index_versions(db, model, documents)


def index_versions(db: Database, model: E5, documents) -> int:
    """Готовит фрагменты и векторы до транзакции записи, возвращает число фрагментов.
    При ошибке подготовки предыдущий индекс остаётся доступен.
    """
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
    """Выполняет операторский поиск с явным порогом. Результат ещё не прошёл допуск."""
    if not 0 <= threshold <= 1:
        raise ValueError("Порог должен быть от 0 до 1")
    query = model.query(question)
    with db.transaction(readonly=True) as conn:
        return vectors.retrieve(conn, query, threshold)
