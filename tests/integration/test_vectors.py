"""Проверки pgvector, замены индекса, ранжирования и поиска с реальной локальной E5."""
import os
from hashlib import sha256

import pytest
from src.filter.adapters.e5 import local_model
from src.filter.repositories import vectors
from src.filter.services.vector_search import reindex, search

pytestmark = pytest.mark.integration


def test_replacement_and_ranking(operator_db, owner):
    """Проверяем порядок равных совпадений и сохранность прежнего индекса при откате."""
    vector = [1.] + [0.] * 383
    other = [0., 1.] + [0.] * 382
    with operator_db.transaction() as conn:
        version, body = conn.execute("SELECT document_version_id, body FROM documents LIMIT 1").fetchone()
        bounds = [(i, i + 5) for i in range(4)]
        vectors.replace(conn, version, body, bounds, [vector] * 4)
        hits = vectors.nearest(conn, vector, 0.99)
        assert [x.ordinal for x in hits] == [0, 1, 2]
        assert hits[0].chunk_hash == sha256(body[:5].encode()).hexdigest()
        assert not vectors.nearest(conn, other, 0.99)
    with pytest.raises(RuntimeError), operator_db.transaction() as conn:
        vectors.replace(conn, version, body, [(0, 5)], [other])
        raise RuntimeError("откат")
    with operator_db.transaction() as conn:
        assert vectors.nearest(conn, vector, 0.99) == hits
        vectors.replace(conn, version, body, bounds, [vector] * 4)
        assert vectors.nearest(conn, vector, 0.99) == hits
    owner.execute("UPDATE document_chunks SET model_revision = repeat('0',40)")
    with operator_db.transaction() as conn:
        assert not vectors.nearest(conn, vector, 0)
    owner.execute("DELETE FROM document_chunks")
    assert not owner.execute(
        "SELECT has_table_privilege('filter_api','document_chunks','SELECT')").fetchone()[0]


@pytest.mark.skipif(os.getenv("RUN_E5") != "1", reason="нужна локальная модель E5")
def test_e5_search(operator_db, owner, filter_conninfo):
    """Индексируем тестовые тексты и проверяем перефразированные вопросы
    и отказ при запросе за пределами предметной области.
    """
    from src.common.db import Database

    from tests.integration.test_chat_repository import ask
    from tests.unit.test_deepseek import ACCESS_QUESTIONS

    model = local_model()
    assert model is local_model()
    with pytest.raises(ValueError):
        model.query("пропуск " * 600)
    with pytest.raises(ValueError):
        model.passages(["текст " * 600])
    docs = dict(owner.execute("SELECT document_version_id, document_id FROM documents"))
    assert reindex(operator_db, model) == len(docs)
    for question, expected in [
        *((question, "access-rules") for question in ACCESS_QUESTIONS),
        ("Какой срок оформления пропуска?", "access-rules"),
        ("Сколько ждать разрешение на вход в здание?", "access-rules"),
        ("Когда мне выдадут пропуск?", "access-rules"),
        ("Как заранее подать заявление на отпуск?", "leave-rules"),
        ("За сколько дней нужно предупредить об отпуске?", "leave-rules"),
    ]:
        hits = search(operator_db, model, question)
        assert hits and docs[hits[0].document_version_id] == expected
    for question in ["Как приготовить пиццу?", "Какая завтра погода?",
                     "Сколько стоит билет на поезд?", "Как поменять пароль?",
                     "Когда придёт зарплата?"]:
        assert not search(operator_db, model, question)
    db = Database(filter_conninfo, name="real-vector-chat")
    db.open()
    try:
        assert "3 дня" in ask(db, "Сколько ждать разрешение на вход в здание?").text
        leave = ask(db, "Как заранее подать заявление на отпуск?")
        assert "14 дней" in leave.text and "пропуска" not in leave.text
        assert ask(db, "Как приготовить пиццу?").refused
        assert [row[0] for row in owner.execute(
            "SELECT topic_id FROM messages ORDER BY created_at")] == ["access", "leave", "other"]
    finally:
        db.close()
        owner.execute("DELETE FROM document_chunks")


def test_concurrent_reindex_reverse_order(operator_db, embeddings):
    from concurrent.futures import ThreadPoolExecutor

    from src.filter.services.vector_search import _reindex_one

    with operator_db.transaction(readonly=True) as conn:
        versions = [row[0] for row in conn.execute("SELECT document_version_id FROM documents")]
    assert len(versions) >= 2

    def rebuild(ids):
        return sum(_reindex_one(operator_db, embeddings, version) for version in ids)

    with ThreadPoolExecutor(max_workers=2) as pool:
        counts = list(pool.map(rebuild, [versions, versions[::-1]]))
    with operator_db.transaction(readonly=True) as conn:
        total = conn.execute("SELECT count(*) FROM document_chunks").fetchone()[0]
    assert counts == [total, total]
