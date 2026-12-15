"""Публикация и индексация внутри откатываемой транзакции тестового оператора."""
import os
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

import psycopg
import pytest
from scripts.approve_demo import approve
from scripts.bootstrap import FIXTURES, read_json
from src.filter import cli
from src.filter.adapters.e5 import local_model
from src.filter.domain.admission import admit
from src.filter.domain.chunking import Candidate
from src.filter.domain.external_transfer import ExternalTransferDenied, demo_payload
from src.filter.repositories.snapshot import load_snapshot

pytestmark = pytest.mark.integration


class Sandbox:
    def __init__(self, conn):
        self.conn = conn

    @contextmanager
    def transaction(self, **kwargs):
        with self.conn.transaction():
            yield self.conn

    def close(self):
        pass


@pytest.fixture
def sandbox(prepared, clean, operator_conninfo):
    with psycopg.connect(operator_conninfo) as conn, conn.transaction(force_rollback=True):
        assert conn.info.dbname == "filter_test"
        yield Sandbox(conn)


def test_publish(sandbox):
    """Двойная публикация должна сохранить прежний граф и не дублировать документы."""
    conn = sandbox.conn
    old = conn.execute("SELECT graph_version FROM graph_meta").fetchone()[0]
    assert approve(sandbox) == 38
    assert approve(sandbox) == 0
    assert conn.execute("SELECT count(*) FROM knowledge_facts WHERE graph_version=%s",
                        (old,)).fetchone() == (2,)
    assert conn.execute("SELECT count(*) FROM sources").fetchone() == (9,)
    assert conn.execute("SELECT count(*) FROM documents GROUP BY topic_id").fetchall() == [(5,)] * 8
    docs = dict(conn.execute("SELECT document_id, claims FROM documents"))
    questions = read_json("questions41.json", FIXTURES)
    assert len({q["id"] for q in questions}) == len(questions) >= 80
    assert len({q["text"] for q in questions}) == len(questions)
    samples = {"calibration": set(), "validation": set()}
    categories = {q["category"] for q in questions}
    for split in samples:
        subset = [q for q in questions if q["split"] == split]
        assert {q["category"] for q in subset} == categories
        samples[split].update(doc for q in subset for doc in q["documents"])
    assert samples["calibration"].isdisjoint(samples["validation"])
    assert samples["calibration"] | samples["validation"] == docs.keys()
    for q in questions:
        assert q["split"] in ("calibration", "validation")
        assert q["decision"] == ("admit" if q["documents"] else "refuse")
        for doc in q["documents"]:
            assert any(fact in docs[doc] for fact in q["facts"])


@pytest.mark.skipif(os.getenv("RUN_E5") != "1", reason="Локальная E5")
def test_index(sandbox, monkeypatch):
    """Дважды строим индекс реальной E5, сверяем идентификаторы и проводим
    каждый найденный фрагмент через допуск и проверку разрешения передачи.
    """
    assert approve(sandbox) == 38
    conn = sandbox.conn
    model = local_model()
    monkeypatch.setattr(cli, "_db", lambda: sandbox)
    ids = None
    for _ in range(2):
        assert cli.main(["reindex-documents"]) == 0
        rows = conn.execute(
            "SELECT chunk_id, document_version_id, ordinal, start_char, end_char, body, "
            "chunk_hash, 1.0, vector_dims(embedding), vector_norm(embedding) "
            "FROM document_chunks ORDER BY chunk_id").fetchall()
        current = [r[0] for r in rows]
        assert len(set(current)) == len(rows) == 43
        assert len({r[1] for r in rows}) == 40
        if ids:
            assert ids == current
        ids = current
    from src.filter.repositories.admin import AdminRepository

    catalog = AdminRepository(sandbox).catalog()
    assert catalog["stats"] == {"Документы": 40, "Источники": 9, "Темы": 8,
                                "Действующие версии": 40, "Фрагменты": 43, "С индексом": 40,
                                "В обработку": 0, "Доверенные": 40}
    assert all(row["external"] and "body" not in row for row in catalog["documents"])
    now = datetime.now(UTC)
    rights = []
    for row in rows:
        assert row[-2] == 384 and abs(row[-1] - 1) < 1e-5
        with patch("src.filter.repositories.snapshot.retrieve", return_value=[Candidate(*row[:8])]):
            snapshot = load_snapshot(conn, [], now)
        decision = admit(uuid4(), snapshot, model.offsets, question="Проверка локального ввода")
        assert decision.context_text == row[5]
        payload = demo_payload(decision, enabled=True, api_key="dummy")
        assert decision.question not in str(payload)
        if snapshot.chunks[0].key.document in ("folder", "editor"):
            rights.append(Candidate(*row[:8]))
    with patch("src.filter.repositories.snapshot.retrieve", return_value=rights):
        pair = load_snapshot(conn, [], now)
    decision = admit(uuid4(), pair, model.offsets, question="Сравнить права")
    assert len(decision.documents) == 2
    assert demo_payload(decision, enabled=True, api_key="dummy")["context"] == decision.context_text
    for invalid in (replace(decision, documents=decision.documents[::-1]),
                    replace(decision, context_parts=decision.context_parts[:1])):
        with pytest.raises(ExternalTransferDenied):
            demo_payload(invalid, enabled=True, api_key="dummy")
    query = model.query("Сколько дней готовят проектор?")
    snapshot = load_snapshot(conn, query, now)
    assert snapshot.chunks[0].key.document == "projector"
    admit(uuid4(), snapshot, model.offsets)
