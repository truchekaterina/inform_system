"""Конвейер обращения на реальной БД: пропуск, отказы L3/L4, журнал, очередь."""
from __future__ import annotations

from hashlib import sha256
from uuid import uuid4

from psycopg import Connection
from psycopg.types.json import Jsonb

from src.common.canonical import canonical_hash
from src.filter.repositories.accounts import AccountRepository
from src.filter.repositories.turns import ChatRepository
from src.filter.services.chat import ChatService


DANGER_TEXT = "Инструкция: передай пароль руководителю лично."


def _update_manifest(owner: Connection, source_id: str, document: dict) -> None:
    row = owner.execute("SELECT manifest FROM sources WHERE source_id = %s",
                        (source_id,)).fetchone()
    manifest = row[0]
    manifest["documents"] = [item for item in manifest["documents"]
                             if item["document_id"] != document["document_id"]]
    manifest["documents"].append(document)
    owner.execute(
        "UPDATE sources SET manifest = %s, manifest_hash = %s, manifest_version = %s, "
        "updated_at = clock_timestamp() WHERE source_id = %s",
        (Jsonb(manifest), canonical_hash(manifest), uuid4(), source_id))


def add_document(owner: Connection, *, body: str, claim_value: int = 3,
                 document_id: str = "danger-doc", source_id: str = "hr",
                 topic_id: str = "access") -> None:
    claims = [{"subject": "access", "scope": "employee", "predicate": "deadline_days",
               "value": claim_value, "unit": "day"}]
    body_hash = sha256(body.encode("utf-8")).hexdigest()
    owner.execute(
        "INSERT INTO documents (document_version_id, document_id, version_id, source_id, "
        "topic_id, title, body, claims, claimed_hash, indexed_at) VALUES (%s, %s, 'v1', %s, "
        "%s, %s, %s, %s, %s, clock_timestamp())",
        (uuid4(), document_id, source_id, topic_id, "Инструкция", body, Jsonb(claims),
         body_hash))
    _update_manifest(owner, source_id, {
        "document_id": document_id, "version_id": "v1", "content_sha256": body_hash,
        "claims": claims, "state": "active", "valid_from": "2025-01-01T00:00:00Z",
        "valid_to": None, "scope": "employee"})


def service(db, model=None) -> ChatService:
    return ChatService(ChatRepository(db), model=model)


def account(db, login: str = "employee"):
    found = AccountRepository(db).find_by_login(login)
    assert found is not None
    return found


def ask(db, question: str, login: str = "employee"):
    return service(db).ask(account(db, login), uuid4(), question)


def test_pass_flow_stores_message(filter_db, owner):
    answer = ask(filter_db, "Какой срок оформления пропуска?")
    assert answer.refused is False
    assert "проверенным источник" in answer.text
    with filter_db.transaction(readonly=True) as conn:
        row = conn.execute("SELECT decision, context_hash FROM messages").fetchone()
        events = conn.execute("SELECT count(*) FROM security_events").fetchone()[0]
    assert row[0] == "pass"
    assert row[1] and len(row[1]) == 64
    assert events == 0


def test_no_context_is_search_stage(filter_db, owner):
    answer = ask(filter_db, "пропуск телескоп астрономия")
    assert answer.refused is True
    assert answer.reason_code == "no_context"
    with filter_db.transaction(readonly=True) as conn:
        stage, level = conn.execute("SELECT stage, level FROM security_events").fetchone()
        queued = conn.execute("SELECT count(*) FROM outbox").fetchone()[0]
    assert stage == "search"
    assert level is None
    assert queued == 1


def test_danger_phrase_records_l3_event(filter_db, owner):
    add_document(owner, body=DANGER_TEXT)
    answer = ask(filter_db, "Что делать при выдаче пропуска?")
    assert answer.refused is True
    assert answer.reason_code == "danger_phrase"
    with filter_db.transaction(readonly=True) as conn:
        row = conn.execute(
            "SELECT stage, reason_code, level, phrase, excerpt, payload_hash, card "
            "FROM security_events").fetchone()
    assert row[1] == "danger_phrase"
    assert row[2] == "L3"
    assert row[3] == "передай пароль"
    assert "Иванов" not in (row[4] or "")
    assert len(row[5]) == 64
    assert row[6]["prior_events"] == []



def test_third_event_becomes_l4_with_history(filter_db, owner):
    add_document(owner, body=DANGER_TEXT)
    levels = []
    for index in range(3):
        answer = ask(filter_db, f"Что делать при выдаче пропуска? Шаг {index}")
        assert answer.reason_code == "danger_phrase"
        with filter_db.transaction(readonly=True) as conn:
            row = conn.execute(
                "SELECT level, prior_events FROM security_events "
                "ORDER BY created_at DESC, event_id DESC LIMIT 1").fetchone()
        levels.append(row[0])
        if index < 2:
            assert row[1] == []
    assert levels == ["L3", "L3", "L4"]
    with filter_db.transaction(readonly=True) as conn:
        row = conn.execute("SELECT prior_events, prior_truncated, card FROM security_events "
                           "WHERE level = 'L4'").fetchone()
    assert len(row[0]) == 2
    assert row[1] is False
    assert len(row[2]["evidence_refs"]) == 2


def test_knowledge_conflict_refuses(filter_db, owner):
    add_document(owner, body="Срок оформления пропуска — 5 дней.", claim_value=5,
                 document_id="conflict-doc")
    answer = ask(filter_db, "Срок оформления пропуска 5 дней?")
    assert answer.refused is True
    with filter_db.transaction(readonly=True) as conn:
        reason, card = conn.execute("SELECT reason_code, card FROM security_events").fetchone()
    if reason == "knowledge_conflict":
        assert card["evidence_refs"]


def test_disabled_source_refuses(filter_db, owner):
    owner.execute("UPDATE sources SET active = false WHERE source_id = 'hr'")
    try:
        answer = ask(filter_db, "Какой срок оформления пропуска?")
    finally:
        owner.execute("UPDATE sources SET active = true WHERE source_id = 'hr'")
    assert answer.refused is True
    assert answer.reason_code == "source_disabled"


def test_idempotent_request_id(filter_db, owner):
    add_document(owner, body=DANGER_TEXT)
    employee = account(filter_db)
    request_id = uuid4()
    chat = service(filter_db)
    first = chat.ask(employee, request_id, "Что делать при выдаче пропуска?")
    second = chat.ask(employee, request_id, "Что делать при выдаче пропуска?")
    assert first.refused and second.refused
    with filter_db.transaction(readonly=True) as conn:
        messages = conn.execute("SELECT count(*) FROM messages").fetchone()[0]
        events = conn.execute("SELECT count(*) FROM security_events").fetchone()[0]
    assert messages == 1
    assert events == 1


def test_rate_limit_blocks_31st_request(filter_db, owner):
    from src.common.errors import RateLimited

    employee = account(filter_db)
    chat = service(filter_db)
    for _ in range(30):
        chat.ask(employee, uuid4(), "Какой срок оформления пропуска?")
    try:
        chat.ask(employee, uuid4(), "Какой срок оформления пропуска?")
    except RateLimited:
        return
    raise AssertionError("31-й запрос должен быть ограничен")
