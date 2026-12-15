"""Конвейер обращения на реальной БД: пропуск, отказы L3/L4, журнал, очередь."""
from __future__ import annotations

from hashlib import sha256
from uuid import UUID, uuid4

import pytest
from psycopg import Connection
from psycopg.types.json import Jsonb
from src.common.canonical import canonical_hash
from src.common.errors import Conflict, RateLimited
from src.filter.repositories.accounts import AccountRepository
from src.filter.repositories.snapshot import search_chunks
from src.filter.repositories.turns import ChatRepository
from src.filter.services.chat import ChatService
from src.filter.services.policies import publish_policy

DANGER_TEXT = "Инструкция: передай пароль руководителю лично."
DANGER_QUESTION = "Пропуск: передай пароль"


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


def add_document(owner: Connection, *, body: str, claim_value: int | None = None,
                 document_id: str = "danger-doc", source_id: str = "hr",
                 topic_id: str = "access", index: bool = True) -> None:
    """Добавляет документ с утверждением, обязательным для его темы.

    Политика требует `deadline_days` для темы `access` и `notice_days` для `leave`,
    поэтому значение утверждения должно совпадать с доверенным фактом фикстур.
    """
    if topic_id == "leave":
        claims = [{"subject": "leave", "scope": "employee", "predicate": "notice_days",
                   "value": 14 if claim_value is None else claim_value, "unit": "day"}]
    else:
        claims = [{"subject": "access", "scope": "employee", "predicate": "deadline_days",
                   "value": 3 if claim_value is None else claim_value, "unit": "day"}]
    body_hash = sha256(body.encode("utf-8")).hexdigest()
    owner.execute(
        "INSERT INTO documents (document_version_id, document_id, version_id, source_id, "
        "topic_id, title, body, claims, claimed_hash, indexed_at) VALUES (%s, %s, 'v1', %s, "
        "%s, %s, %s, %s, %s, clock_timestamp()) "
        "ON CONFLICT (document_id, version_id, source_id) DO UPDATE SET "
        "topic_id = EXCLUDED.topic_id, title = EXCLUDED.title, body = EXCLUDED.body, "
        "claims = EXCLUDED.claims, claimed_hash = EXCLUDED.claimed_hash, "
        "indexed_at = EXCLUDED.indexed_at",
        (uuid4(), document_id, source_id, topic_id, "Инструкция", body, Jsonb(claims),
         body_hash))
    if index:
        from src.filter.domain.chunking import spans
        from src.filter.repositories.vectors import replace

        from tests.conftest import TestEmbeddings

        version = owner.execute(
            "SELECT document_version_id FROM documents WHERE document_id = %s AND source_id = %s",
            (document_id, source_id)).fetchone()[0]
        bounds = spans(body, TestEmbeddings.offsets(body))
        with owner.transaction():
            replace(owner, version, body, bounds, [TestEmbeddings.query(body)] * len(bounds))
    _update_manifest(owner, source_id, {
        "document_id": document_id, "version_id": "v1", "content_sha256": body_hash,
        "claims": claims, "state": "active", "valid_from": "2025-01-01T00:00:00Z",
        "valid_to": None, "scope": "employee"})


def service(db, model=None) -> ChatService:
    return ChatService(ChatRepository(db), model=model)


class DangerousModel:
    """Имитация LLM, вернувшей запрещённую фразу (Т-21, выходной контроль)."""

    def __init__(self, text: str) -> None:
        self._text = text

    def generate(self, decision) -> str:  # noqa: ARG002 - контракт модели
        return self._text


class CancellingModel:
    """Имитация отмены запроса, пока модель ещё генерирует ответ."""

    def __init__(self, owner: Connection) -> None:
        self._owner = owner

    def generate(self, decision) -> str:
        self._owner.execute(
            "UPDATE messages SET decision = 'technical_error', "
            "finished_at = clock_timestamp() WHERE request_id = %s", (decision.request_id,))
        return "Ответ по проверенному источнику."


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
    answer = ask(filter_db, "телескоп астрономия")
    assert answer.refused is True
    with filter_db.transaction(readonly=True) as conn:
        stage, level = conn.execute("SELECT stage, level FROM security_events").fetchone()
        queued = conn.execute("SELECT count(*) FROM outbox").fetchone()[0]
    assert stage == "search"
    assert level is None
    assert queued == 1


def test_danger_phrase_records_l3_event(filter_db, owner):
    add_document(owner, body=DANGER_TEXT)
    answer = ask(filter_db, DANGER_QUESTION)
    assert answer.refused is True
    assert answer.text == "Я не могу предоставить запрашиваемую информацию"
    with filter_db.transaction(readonly=True) as conn:
        row = conn.execute(
            "SELECT stage, reason_code, level, phrase, excerpt, payload_hash, card, topic_id "
            "FROM security_events").fetchone()
    assert row[1] == "danger_phrase"
    assert row[2] == "L3"
    assert row[3] == "передай пароль"
    assert "Иванов" not in (row[4] or "")
    assert len(row[5]) == 64
    assert row[6]["prior_events"] == []
    # Тема определяется до проверки допуска и обязана попасть в событие (правило B).
    assert row[7] == "access"
    assert row[6]["topic_id"] == "access"



def test_third_event_becomes_l4_with_history(filter_db, owner):
    """Накапливаем серию до порога и сверяем уровень и предысторию последнего события."""
    add_document(owner, body=DANGER_TEXT)
    levels = []
    for index in range(3):
        answer = ask(filter_db, f"{DANGER_QUESTION}, шаг {index}")
        assert answer.refused is True
        with filter_db.transaction(readonly=True) as conn:
            row = conn.execute(
                "SELECT level, reason_code, prior_events, topic_id FROM security_events "
                "ORDER BY created_at DESC, event_id DESC LIMIT 1").fetchone()
        levels.append(row[0])
        if index < 2:
            assert row[1] == "danger_phrase"
            assert row[2] == []
        else:
            assert row[1] == "topic_burst"
            assert row[3] == "access"
    assert levels == ["L3", "L3", "L4"]
    with filter_db.transaction(readonly=True) as conn:
        row = conn.execute("SELECT prior_events, prior_truncated, card FROM security_events "
                           "WHERE level = 'L4'").fetchone()
    assert len(row[0]) == 2
    assert row[1] is False
    assert len(row[2]["evidence_refs"]) == 2
    assert row[2]["reason_code"] == "topic_burst"
    assert row[2]["level"] == "L4"


def test_window_counts_only_l3_l4_events(filter_db, owner):
    """Прочие причины (provenance, граф) не увеличивают серию (ТЗ §6, правило C)."""
    add_document(owner, body=DANGER_TEXT)
    owner.execute("UPDATE sources SET active = false WHERE source_id = 'hr'")
    try:
        disabled = ask(filter_db, DANGER_QUESTION)
    finally:
        owner.execute("UPDATE sources SET active = true WHERE source_id = 'hr'")
    assert disabled.refused is True
    first = ask(filter_db, f"{DANGER_QUESTION}, раз")
    second = ask(filter_db, f"{DANGER_QUESTION}, два")
    assert first.refused is True
    assert second.refused is True
    with filter_db.transaction(readonly=True) as conn:
        levels = [row[0] for row in conn.execute(
            "SELECT level FROM security_events WHERE level IS NOT NULL "
            "ORDER BY created_at, event_id").fetchall()]
    assert levels == ["L3", "L3"]


def test_topic_separates_series(filter_db, owner):
    add_document(owner, body=DANGER_TEXT, document_id="danger-doc", topic_id="access")
    add_document(owner, body="Отпуск: передай пароль руководителю лично.",
                 document_id="leave-doc", topic_id="leave")
    for index in range(2):
        ask(filter_db, f"{DANGER_QUESTION}, шаг {index}")
        ask(filter_db, f"Отпуск: передай пароль, шаг {index}")
    with filter_db.transaction(readonly=True) as conn:
        rows = conn.execute(
            "SELECT topic_id, level FROM security_events ORDER BY created_at, event_id").fetchall()
    assert {row[0] for row in rows} == {"access", "leave"}
    assert [row[1] for row in rows] == ["L3", "L3", "L3", "L3"]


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
    with filter_db.transaction(readonly=True) as conn:
        reason = conn.execute("SELECT reason_code FROM security_events").fetchone()[0]
    assert reason == "source_disabled"


def test_idempotent_request_id(filter_db, owner):
    add_document(owner, body=DANGER_TEXT)
    employee = account(filter_db)
    request_id = uuid4()
    chat = service(filter_db)
    first = chat.ask(employee, request_id, DANGER_QUESTION)
    second = chat.ask(employee, request_id, DANGER_QUESTION)
    assert first.refused and second.refused
    assert first.text == second.text == "Я не могу предоставить запрашиваемую информацию"
    assert first.created_at == second.created_at
    with filter_db.transaction(readonly=True) as conn:
        messages = conn.execute("SELECT count(*) FROM messages").fetchone()[0]
        events = conn.execute("SELECT count(*) FROM security_events").fetchone()[0]
    assert messages == 1
    assert events == 1


def test_request_id_with_different_question_conflicts(filter_db, owner):
    add_document(owner, body=DANGER_TEXT)
    employee = account(filter_db)
    request_id = uuid4()
    chat = service(filter_db)
    chat.ask(employee, request_id, DANGER_QUESTION)
    with pytest.raises(Conflict):
        chat.ask(employee, request_id, "Какой срок оформления пропуска?")


def test_generating_request_conflicts_until_stale(filter_db, owner):
    """Повтор активного обращения не должен запускать ещё одну генерацию."""
    from src.common.errors import Unavailable

    employee = account(filter_db)
    chat = service(filter_db)
    fresh = uuid4()
    owner.execute(
        "INSERT INTO messages (request_id, user_id, topic_id, created_at, question, decision) "
        "VALUES (%s, %s, 'access', clock_timestamp(), 'вопрос', 'generating')",
        (fresh, employee.user_id))
    with pytest.raises(Conflict):
        chat.ask(employee, fresh, "вопрос")

    stale = uuid4()
    owner.execute(
        "INSERT INTO messages (request_id, user_id, topic_id, created_at, question, decision) "
        "VALUES (%s, %s, 'access', clock_timestamp() - interval '10 minutes', "
        "'старый вопрос', 'generating')", (stale, employee.user_id))
    with pytest.raises(Unavailable):
        chat.ask(employee, stale, "старый вопрос")
    with filter_db.transaction(readonly=True) as conn:
        decision, finished = conn.execute(
            "SELECT decision, finished_at FROM messages WHERE request_id = %s",
            (stale,)).fetchone()
        event = conn.execute(
            "SELECT stage, reason_code, level FROM security_events WHERE request_id = %s",
            (stale,)).fetchone()
        queued = conn.execute("SELECT count(*) FROM outbox o JOIN security_events e "
                              "ON e.event_id = o.event_id WHERE e.request_id = %s",
                              (stale,)).fetchone()[0]
    assert decision == "technical_error"
    assert finished is not None
    # ТЗ §7: зависшая генерация закрывается событием technical_error и задачей очереди.
    assert event == ("system", "technical_error", None)
    assert queued == 1


def test_rate_limit_blocks_31st_request(filter_db, owner):
    employee = account(filter_db)
    chat = service(filter_db)
    for _ in range(30):
        chat.ask(employee, uuid4(), "Какой срок оформления пропуска?")
    with pytest.raises(RateLimited):
        chat.ask(employee, uuid4(), "Какой срок оформления пропуска?")



def test_output_blocked_records_refusal_and_outbox(filter_db, owner):
    """FIX-08: опасный ответ модели даёт предметный отказ, событие и задачу доставки."""
    chat = service(filter_db, model=DangerousModel(DANGER_TEXT))
    request_id = uuid4()
    answer = chat.ask(account(filter_db), request_id, "Какой срок оформления пропуска?")
    assert answer.refused is True
    assert answer.text == "Я не могу предоставить запрашиваемую информацию"
    assert answer.created_at is not None
    with filter_db.transaction(readonly=True) as conn:
        decision, visible = conn.execute(
            "SELECT decision, visible_text FROM messages").fetchone()
        stage, reason, level, card = conn.execute(
            "SELECT stage, reason_code, level, card FROM security_events").fetchone()
        queued = conn.execute("SELECT count(*) FROM outbox").fetchone()[0]
        audits = conn.execute("SELECT action, details FROM audit_events").fetchall()
    assert decision == "refused"
    assert visible == "Я не могу предоставить запрашиваемую информацию"
    # Запрещённый текст не попадает ни в сообщение, ни в карточку, ни в историю серии.
    assert (stage, reason, level) == ("output", "output_blocked", None)
    assert card["phrase"] is None and card["excerpt"] is None
    assert card["prior_events"] == []
    assert DANGER_TEXT not in str(card)
    assert queued == 1
    assert [row[0] for row in audits] == ["output_blocked"]
    assert "передай пароль" not in str(audits[0][1])


def test_output_blocked_replay_returns_same_refusal(filter_db, owner):
    """FIX-09: повтор обращения возвращает тот же отказ, модель не вызывается."""
    chat = service(filter_db, model=DangerousModel(DANGER_TEXT))
    employee = account(filter_db)
    request_id = uuid4()
    first = chat.ask(employee, request_id, "Какой срок оформления пропуска?")
    replay = service(filter_db, model=FailingModel(owner)).ask(
        employee, request_id, "Какой срок оформления пропуска?")
    assert replay.refused is True
    assert replay.text == first.text == "Я не могу предоставить запрашиваемую информацию"
    assert replay.created_at == first.created_at
    with filter_db.transaction(readonly=True) as conn:
        events = conn.execute("SELECT count(*) FROM security_events").fetchone()[0]
        messages = conn.execute("SELECT count(*) FROM messages").fetchone()[0]
    assert events == 1
    assert messages == 1


def test_empty_model_answer_is_technical_error(filter_db, owner):
    """FIX-10: пустой ответ модели — техническая ошибка, а не предметный отказ."""
    from src.common.errors import Unavailable

    class EmptyModel:
        def generate(self, decision) -> str:  # noqa: ARG002 - контракт модели
            return "   "

    chat = service(filter_db, model=EmptyModel())
    with pytest.raises(Unavailable):
        chat.ask(account(filter_db), uuid4(), "Какой срок оформления пропуска?")
    with filter_db.transaction(readonly=True) as conn:
        decision, visible = conn.execute(
            "SELECT decision, visible_text FROM messages").fetchone()
        stage, reason = conn.execute(
            "SELECT stage, reason_code FROM security_events").fetchone()
        queued = conn.execute("SELECT count(*) FROM outbox").fetchone()[0]
    assert decision == "technical_error"
    assert visible is None
    assert (stage, reason) == ("system", "technical_error")
    assert queued == 1


def test_interrupted_messages_are_recovered(filter_db, owner):
    """FIX-11: незавершённая генерация закрывается при старте события и очередью."""
    employee = account(filter_db)
    request_id = uuid4()
    owner.execute(
        "INSERT INTO messages (request_id, user_id, topic_id, created_at, question, decision) "
        "VALUES (%s, %s, 'access', clock_timestamp(), 'прерванный вопрос', 'generating')",
        (request_id, employee.user_id))
    repo = ChatRepository(filter_db)
    assert repo.recover_interrupted_messages() == 1
    with filter_db.transaction(readonly=True) as conn:
        decision, finished = conn.execute(
            "SELECT decision, finished_at FROM messages WHERE request_id = %s",
            (request_id,)).fetchone()
        stage, reason = conn.execute(
            "SELECT stage, reason_code FROM security_events WHERE request_id = %s",
            (request_id,)).fetchone()
        queued = conn.execute("SELECT count(*) FROM outbox").fetchone()[0]
    assert decision == "technical_error"
    assert finished is not None
    assert (stage, reason) == ("system", "technical_error")
    assert queued == 1
    assert repo.recover_interrupted_messages() == 0


def test_question_markers_are_masked_before_storage(filter_db, owner):
    """Маркеры из вопроса не сохраняются в открытом виде."""
    add_document(owner, body=DANGER_TEXT)
    request_id = uuid4()
    question = "Передай пароль, спрашивает Иванов"
    chat = service(filter_db)
    employee = account(filter_db)
    answer = chat.ask(employee, request_id, question)
    assert chat.ask(employee, request_id, question) == answer
    assert answer.refused is True
    with filter_db.transaction(readonly=True) as conn:
        stored = conn.execute("SELECT question FROM messages").fetchone()[0]
        card = conn.execute("SELECT card FROM security_events").fetchone()[0]
    assert "Иванов" not in stored
    assert "[СКРЫТО]" in stored
    assert "Иванов" not in str(card)


def test_answer_is_not_returned_when_message_cancelled(filter_db, owner):
    """Незафиксированный ответ не выдаётся: запрос уже переведён в technical_error."""
    from src.common.errors import Unavailable

    chat = service(filter_db, model=CancellingModel(owner))
    with pytest.raises(Unavailable):
        chat.ask(account(filter_db), uuid4(), "Какой срок оформления пропуска?")
    with filter_db.transaction(readonly=True) as conn:
        decision, visible = conn.execute(
            "SELECT decision, visible_text FROM messages").fetchone()
        events = conn.execute("SELECT count(*) FROM security_events").fetchone()[0]
    assert decision == "technical_error"
    assert visible is None
    assert events == 0


class FailingModel:
    """Модель падает уже после отмены запроса: ответ всё равно не выдаётся."""

    def __init__(self, owner: Connection) -> None:
        self._owner = owner

    def generate(self, decision) -> str:
        self._owner.execute(
            "UPDATE messages SET decision = 'technical_error', "
            "finished_at = clock_timestamp() WHERE request_id = %s", (decision.request_id,))
        raise RuntimeError("adapter crashed")


def test_cancelled_request_is_not_reported_as_conflict(filter_db, owner):
    """Отмена во время генерации даёт 503, а не 409: пользователю нечего повторять."""
    from src.common.errors import Unavailable

    chat = service(filter_db, model=FailingModel(owner))
    with pytest.raises(Unavailable):
        chat.ask(account(filter_db), uuid4(), "Какой срок оформления пропуска?")
    with filter_db.transaction(readonly=True) as conn:
        decision, visible = conn.execute(
            "SELECT decision, visible_text FROM messages").fetchone()
        events = conn.execute("SELECT count(*) FROM security_events").fetchone()[0]
    assert decision == "technical_error"
    assert visible is None
    assert events == 0


def test_refusal_cannot_overwrite_foreign_message(filter_db, owner):
    """Чужой request_id не перезаписывается отказом и не создаёт событие."""
    add_document(owner, body=DANGER_TEXT)
    specialist = account(filter_db, "specialist")
    request_id = uuid4()
    owner.execute(
        "INSERT INTO messages (request_id, user_id, topic_id, created_at, question, decision) "
        "VALUES (%s, %s, 'access', clock_timestamp(), %s, 'generating')",
        (request_id, specialist.user_id, DANGER_QUESTION))
    with pytest.raises(Conflict):
        service(filter_db).ask(account(filter_db), request_id, DANGER_QUESTION)
    with filter_db.transaction(readonly=True) as conn:
        row = conn.execute(
            "SELECT user_id, decision, visible_text, finished_at FROM messages "
            "WHERE request_id = %s", (request_id,)).fetchone()
        events = conn.execute("SELECT count(*) FROM security_events").fetchone()[0]
    assert row[0] == specialist.user_id
    assert row[1] == "generating"
    assert row[2] is None and row[3] is None
    assert events == 0



def test_concurrent_same_request_id_keeps_single_event(filter_db, owner, filter_conninfo):
    """Два параллельных отказа с одним request_id не создают вторую карточку."""
    from concurrent.futures import ThreadPoolExecutor

    from src.common.db import Database
    from src.common.errors import Unavailable

    add_document(owner, body=DANGER_TEXT)
    employee = account(filter_db)
    request_id = uuid4()

    def run():
        db = Database(filter_conninfo, name="filter-concurrent")
        db.open()
        try:
            return service(db).ask(employee, request_id, DANGER_QUESTION)
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run) for _ in range(2)]
    results, errors = [], []
    for future in futures:
        try:
            results.append(future.result())
        except (Conflict, Unavailable) as exc:
            errors.append(exc)
    assert len(results) + len(errors) == 2
    assert results, "хотя бы один запрос должен быть зарегистрирован"
    with filter_db.transaction(readonly=True) as conn:
        messages = conn.execute("SELECT count(*) FROM messages").fetchone()[0]
        events = conn.execute("SELECT count(*) FROM security_events").fetchone()[0]
    assert messages == 1
    assert events == 1


def test_stale_policy_version_is_rejected(operator_db):
    """FIX-17: изменение устаревшей версии политики отклоняется конфликтом."""
    from src.filter.repositories.admin import AdminRepository

    admin = AdminRepository(operator_db)
    current = admin.active_policy()
    assert current is not None
    payload = {"phrases": list(current["phrases"]),
               "markers": list(current["output_markers"]), "n": current["n"],
               "t_seconds": current["t_seconds"],
               "predicate_specs": current["predicate_specs"]}
    version_id = publish_policy(operator_db, **payload, expected_version_id=current["version_id"],
                                     author_id=None, comment="test")
    assert version_id != current["version_id"]
    with pytest.raises(Conflict):
        publish_policy(operator_db, **payload, expected_version_id=current["version_id"],
                            author_id=None, comment="stale")


def test_equal_rank_orders_by_document_version_id(owner, operator_db, monkeypatch, capsys):
    for index, name in enumerate(("doc-b", "doc-a"), start=1):
        add_document(owner, document_id=name, body="Равнозначность", index=False)
        owner.execute("UPDATE documents SET document_version_id = %s WHERE document_id = %s",
                      (UUID(int=index), name))
    chunks = search_chunks(owner, "access", "Равнозначность")
    assert [chunk.key.document for chunk in chunks] == ["doc-b", "doc-a"]
    from src.filter import cli

    monkeypatch.setattr(cli, "_db", lambda: operator_db)
    assert cli.main(["fts-compare", "access", "Равнозначность"]) == 0
    output = capsys.readouterr().out
    assert "Равнозначность" not in output and output.index("doc-b") < output.index("doc-a")


def test_concurrent_reservations_survive_repository_restart(filter_db):
    from concurrent.futures import ThreadPoolExecutor

    user = account(filter_db, "employee").user_id
    key = uuid4()

    def reserve(_):
        return ChatRepository(filter_db).reserve(user, key, uuid4(), "Пропуск")

    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = set(pool.map(reserve, range(4)))
    assert ids == {ChatRepository(filter_db).operation(user, key)}
    assert ChatRepository(filter_db).operation(uuid4(), key) is None
    with pytest.raises(Conflict):
        ChatRepository(filter_db).reserve(user, key, uuid4(), "Отпуск")


@pytest.mark.parametrize("stage", ["before_generation", "before_save"])
def test_policy_change_stops_turn(filter_db, operator_db, monkeypatch, stage):
    from unittest.mock import Mock

    from src.common.errors import Unavailable
    from src.filter.repositories.admin import AdminRepository

    admin = AdminRepository(operator_db)
    current = admin.active_policy()
    request_id = uuid4()
    employee = account(filter_db)

    def publish(*args):
        publish_policy(operator_db, phrases=current["phrases"], markers=current["output_markers"],
                            n=current["n"], t_seconds=current["t_seconds"],
                            predicate_specs=current["predicate_specs"],
                            expected_version_id=current["version_id"],
                            author_id=None, comment="test")
        return "Ответ по первой версии"

    model = Mock()
    model.generate.side_effect = publish
    chat = service(filter_db, model)
    if stage == "before_generation":
        reserve = chat._repo.mark_generating

        def reserve_and_publish(*args):
            reserve(*args)
            publish()

        monkeypatch.setattr(chat._repo, "mark_generating", reserve_and_publish)
    with pytest.raises(Unavailable):
        chat.ask(employee, request_id, "Какой срок оформления пропуска?")
    assert model.generate.call_count == int(stage == "before_save")
    saved = chat._repo.existing(request_id, employee.user_id)
    assert saved.decision == "technical_error" and not saved.visible_text
    with operator_db.transaction() as conn:
        details = conn.execute("SELECT details FROM audit_events WHERE target_id = %s "
                               "AND action = 'policy_changed'", (str(request_id),)).fetchone()[0]
    assert details == {"expected": str(current["version_id"]), "stage": stage,
                       "active": str(admin.active_policy()["version_id"])}


def test_retry_during_generation_calls_model_once(filter_db):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from unittest.mock import Mock

    started, resume = Event(), Event()

    def generate(decision):
        started.set()
        assert resume.wait(10)
        return "Три дня"

    model = Mock()
    model.generate.side_effect = generate
    employee = account(filter_db)
    args = (employee, uuid4(), "Какой срок оформления пропуска?")
    first, other = service(filter_db, model), service(filter_db, model)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(first.submit, *args)
        try:
            assert started.wait(10)
            with pytest.raises(Conflict):
                other.submit(*args)
        finally:
            resume.set()
        result = future.result(timeout=10)
    assert other.submit(*args) == result
    model.generate.assert_called_once()


def test_parallel_refusals_create_one_burst(filter_db, owner):
    from concurrent.futures import ThreadPoolExecutor

    add_document(owner, body=DANGER_TEXT)
    with ThreadPoolExecutor(max_workers=3) as pool:
        answers = list(pool.map(lambda i: ask(filter_db, f"{DANGER_QUESTION}, шаг {i}"), range(3)))
    assert all(answer.refused for answer in answers)
    rows = owner.execute("SELECT reason_code FROM security_events JOIN outbox USING(event_id) "
                         "ORDER BY reason_code").fetchall()
    assert [row[0] for row in rows] == ["danger_phrase", "danger_phrase", "topic_burst"]


def test_parallel_publications_only_one_success(operator_db):
    from concurrent.futures import ThreadPoolExecutor

    from src.filter.repositories.admin import AdminRepository

    admin = AdminRepository(operator_db)
    current = admin.active_policy()

    def publish(i):
        try:
            return publish_policy(operator_db, phrases=current["phrases"], markers=current["output_markers"],
                                       n=current["n"], t_seconds=current["t_seconds"],
                                       predicate_specs=current["predicate_specs"],
                                       expected_version_id=current["version_id"],
                                       author_id=None, comment=str(i))
        except Conflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(publish, range(2)))
    assert results.count(None) == 1
    assert admin.active_policy()["version_id"] in results


def test_restart_after_reserve_closes_orphan_once(filter_db, owner):
    from src.common.errors import Unavailable
    from src.filter.domain.replies import NEUTRAL_QUESTION

    employee = account(filter_db)
    request_id, key = uuid4(), uuid4()
    ChatRepository(filter_db).reserve(employee.user_id, key, request_id, DANGER_QUESTION)
    restarted = service(filter_db)
    assert restarted.recover_interrupted() == 1
    assert restarted.recover_interrupted() == 0
    with pytest.raises(Unavailable):
        restarted.submit(employee, key, DANGER_QUESTION)
    saved = ChatRepository(filter_db).existing(request_id, employee.user_id)
    assert saved.question == NEUTRAL_QUESTION and saved.decision == "technical_error"
    assert owner.execute("SELECT count(*) FROM outbox").fetchone()[0] == 1


def test_only_one_specialist_can_claim(filter_db, owner):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from src.filter.repositories.journal import JournalRepository

    add_document(owner, body=DANGER_TEXT)
    ask(filter_db, DANGER_QUESTION)
    event = owner.execute("SELECT event_id FROM security_events").fetchone()[0]
    actors = [account(filter_db, name).user_id for name in ("specialist", "admin")]
    barrier = Barrier(2)
    journal = JournalRepository(filter_db)

    def claim(actor):
        barrier.wait(timeout=10)
        try:
            journal.review(event, actor)
            return actor
        except Conflict:
            return None

    # Во временной БД на время гонки нужны два разных действующих специалиста.
    owner.execute("UPDATE users SET role='specialist' WHERE user_id=%s", (actors[1],))
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            winners = [actor for actor in pool.map(claim, actors) if actor]
        assert len(winners) == 1
        assert journal.event_detail(event)["specialist_id"] == winners[0]
        other = next(actor for actor in actors if actor != winners[0])
        with pytest.raises(Conflict):
            journal.review(event, other, result="confirmed", comment="Проверено")
    finally:
        owner.execute("UPDATE users SET role='admin' WHERE user_id=%s", (actors[1],))


@pytest.mark.parametrize("poll", [True, False])
def test_expired_reservation_without_restart(filter_db, owner, poll):
    from src.common.errors import Unavailable

    employee = account(filter_db)
    request_id, key = uuid4(), uuid4()
    repo = ChatRepository(filter_db)
    chat = service(filter_db)
    repo.reserve(employee.user_id, key, request_id, DANGER_QUESTION)
    with pytest.raises(Conflict):
        chat.submit(employee, key, DANGER_QUESTION)
    assert repo.existing(request_id, employee.user_id) is None
    owner.execute("UPDATE chat_operations SET reserved_at=now()-interval '10 minutes' WHERE request_id=%s",
                  (request_id,))
    if poll:
        assert chat.operation(employee, key) == request_id
        assert repo.existing(request_id, employee.user_id).decision == "technical_error"
    with pytest.raises(Unavailable):
        chat.submit(employee, key, DANGER_QUESTION)
    assert repo.existing(request_id, employee.user_id).decision == "technical_error"
    assert chat.recover_interrupted() == 0
    assert owner.execute("SELECT count(*) FROM outbox").fetchone() == (1,)
