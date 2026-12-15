"""Индексация версий и диагностический поиск из команд оператора.
Связывает токенизатор и E5 с репозиторием pgvector. В чате результаты
извлекаются внутри согласованного снимка через repositories.snapshot.
"""
from uuid import UUID

from src.common.clock import utcnow
from src.common.db import Database
from src.filter.adapters.e5 import E5
from src.filter.domain.chunking import spans
from src.filter.repositories import documents as records
from src.filter.repositories import vectors
from src.filter.repositories.snapshot import trusted_body
from src.filter.repositories.vectors import THRESHOLD


def reindex(db: Database, model: E5) -> int:
    """Каждая версия фиксируется отдельно. Повтор безопасен после частичного сбоя."""
    after = None
    total = 0
    while True:
        with db.transaction(readonly=True) as conn:
            page = vectors.version_ids(conn, after)
        if not page:
            return total
        for version in page:
            total += _reindex_one(db, model, version)
        after = page[-1]


def _reindex_one(db: Database, model: E5, version: UUID) -> int:
    with db.transaction(readonly=True, isolation="REPEATABLE READ") as conn:
        body = trusted_body(conn, version, utcnow())
    prepared = prepare_index(model, version, body) if body is not None else None
    with db.transaction() as conn:
        vectors.lock_index(conn, version)
        current = trusted_body(conn, version, utcnow(), lock=True)
        if current is None:
            vectors.discard(conn, version)
            return 0
        if prepared is None or current != body:
            raise ValueError("Доверенная версия изменилась. Повторите индексацию.")
        vectors.replace(conn, *prepared)
        return len(prepared[2])


def index_versions(db: Database, model: E5, documents, *, actor: UUID | None = None) -> int:
    """Явный выбор версии для администратора либо контролируемой диагностики оператора."""
    total = 0
    for version, body in documents:
        item = prepare_index(model, version, body)
        with db.transaction() as conn:
            vectors.replace(conn, *item, actor=actor)
            if actor is not None:
                records.audit_document(conn, version, "document.index", {"chunks": len(item[2])}, actor=actor)
        total += len(item[2])
    return total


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
