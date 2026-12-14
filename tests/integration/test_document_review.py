"""Операторский цикл версии в тестовой БД. Проверяем независимость индекса,
утверждения источника и разрешения передачи внешнему провайдеру.
"""
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from src.common.errors import DomainDenial
from src.filter.adapters.document_text import ImportFailure
from src.filter.domain.admission import admit
from src.filter.domain.external_transfer import ExternalTransferDenied, demo_payload
from src.filter.domain.manifest import ChunkKey
from src.filter.repositories.admin import AdminRepository
from src.filter.repositories.snapshot import load_snapshot
from src.filter.services.document_import import import_draft
from src.filter.services.document_review import approve_document, index_document, inspect_document

from tests.integration.test_demo41 import sandbox as review_db  # noqa: F401

pytestmark = pytest.mark.integration


def test_review(review_db, embeddings):  # noqa: F811
    """Находим проиндексированный черновик, проверяем отказ до утверждения
    и локальный допуск после него. Внешняя передача по-прежнему запрещена.
    """
    sandbox = review_db
    args = (sandbox, ChunkKey("hr", "extra", "v1"), "access", "Срок",
            "test.txt", "Пропуск оформляют 3 дня.".encode())
    claims = [dict(subject="access", scope="employee", predicate="deadline_days", value=3, unit="day")]
    version = UUID(import_draft(*args, claims=claims)["id"])
    with pytest.raises(ImportFailure):
        import_draft(*args)
    assert index_document(sandbox, version, embeddings) == 1
    query = embeddings.query("Пропуск")
    before = load_snapshot(sandbox.conn, query, datetime.now(UTC))
    with pytest.raises(DomainDenial, match="source_invalid_version"):
        admit(uuid4(), before, embeddings.offsets)
    with pytest.raises(ImportFailure):
        approve_document(sandbox, version, "invalid")
    approve_document(sandbox, version, inspect_document(sandbox, version)["fingerprint"])
    from scripts.bootstrap import bootstrap

    bootstrap(sandbox)
    assert inspect_document(sandbox, version)["in_manifest"]
    after = load_snapshot(sandbox.conn, query, datetime.now(UTC))
    decision = admit(uuid4(), after, embeddings.offsets)
    with pytest.raises(ExternalTransferDenied):
        demo_payload(decision, enabled=True, api_key="dummy")
    stats = AdminRepository(sandbox).catalog()["stats"]
    assert stats["Доверенные"] == 3 and stats["С индексом"] == 1


@pytest.mark.parametrize("ext", ["pdf", "docx", "txt"])
def test_operator_cli_files(review_db, monkeypatch, capsys, ext):  # noqa: F811
    """Проводим поддерживаемые форматы через CLI с подменой стандартного ввода."""
    import io
    import json
    import sys

    from src.filter import cli

    from tests.unit.test_document_text import docx, pdf

    data = {"txt": lambda: b"Policy", "pdf": pdf, "docx": docx}[ext]()
    monkeypatch.setattr(cli, "_db", lambda: review_db)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data)))
    assert cli.main(["import-document", "--name", "sample." + ext, "--source", "hr",
                     "--document", "extra", "--version", "v1", "--topic", "access",
                     "--title", "Test"]) == 0
    version = json.loads(capsys.readouterr().out)["id"]
    assert cli.main(["inspect-document", version]) == 0
    status = json.loads(capsys.readouterr().out)
    assert not status["in_manifest"] and status["chunks"] == 0
    assert cli.main(["approve-document", version, "--fingerprint", status["fingerprint"]]) == 1


def test_catalog_counts_documents_across_versions(review_db, embeddings):  # noqa: F811
    """Вторая версия без индекса меняет очередь обработки, сохраняя число документов."""
    admin = AdminRepository(review_db)
    args = ("access", "Срок", "test.txt", "Пропуск оформляют 3 дня.".encode())
    first = import_draft(review_db, ChunkKey("hr", "extra", "v1"), *args)
    index_document(review_db, UUID(first["id"]), embeddings)
    before = admin.catalog()["stats"]
    import_draft(review_db, ChunkKey("hr", "extra", "v2"), *args)
    after = admin.catalog()["stats"]
    assert after == {**before, "В обработку": before["В обработку"] + 1}


def test_atomic_indexed_import(review_db, embeddings, monkeypatch):  # noqa: F811
    from src.filter.adapters import e5
    from src.filter.repositories import vectors

    args = (review_db, ChunkKey("hr", "atomic", "v1"), "access", "Срок",
            "test.txt", "Пропуск оформляют 3 дня.".encode())
    monkeypatch.setattr(e5, "local_model", lambda: embeddings)
    with monkeypatch.context() as patch:
        def fail(*args):
            raise ValueError("index")

        patch.setattr(vectors, "replace", fail)
        with pytest.raises(ValueError, match="index"):
            import_draft(*args, index=True)
    # Повтор того же номера возможен только после отката вставки версии.
    result = import_draft(*args, index=True)
    assert result["Фрагменты"] == 1
    assert inspect_document(review_db, UUID(result["id"]))["chunks"] == 1
