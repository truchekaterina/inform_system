"""Проверяет последовательность допуска, записи в PostgreSQL и внешней генерации.
HTTP провайдера заменён имитацией, чтобы видеть состав запроса без внешней передачи.
"""
import json
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from src.common.config import Settings
from src.common.errors import Unavailable
from src.filter.adapters.deepseek import DeepSeekModel
from src.filter.domain.replies import DEFAULT_VISIBLE
from src.filter.repositories.turns import ChatRepository
from src.filter.services.policies import publish_policy

from tests.integration.test_chat_repository import DANGER_TEXT, account, add_document, service
from tests.unit.test_deepseek import ACCESS_QUESTIONS, DEMO_PROMPT, KEY, QUESTION, TEXT, completion

pytestmark = pytest.mark.integration


@pytest.fixture
def external(filter_db, monkeypatch):
    monkeypatch.setenv("MODEL_TYPE", "deepseek")
    monkeypatch.setenv("DEEPSEEK_DEMO_ONLY", "1")
    monkeypatch.setenv("DEEPSEEK_API_KEY", KEY)
    handler = Mock()
    model = Mock(wraps=DeepSeekModel(Settings.from_env(), transport=httpx.MockTransport(handler),
                                    can_transfer=ChatRepository(filter_db).can_transfer))
    return service(filter_db, model), model, handler


def test_generation_after_commit(filter_db, external, owner):
    """Из обработчика HTTP проверяем уже видимое состояние generating и отсутствие
    открытой транзакции. Повтор обращения должен вернуть сохранённый результат.
    """
    chat, model, handler = external
    request_id = uuid4()

    def respond(request):
        state = owner.execute("SELECT decision, visible_text FROM messages WHERE request_id=%s",
                              (request_id,)).fetchone()
        assert state == ("generating", None)
        assert not owner.execute(
            "SELECT 1 FROM pg_stat_activity WHERE usename='test_api' AND state='idle in transaction'"
        ).fetchone()
        messages = json.loads(request.content)["messages"]
        assert json.loads(messages[1]["content"]) == {"question": DEMO_PROMPT, "context": TEXT}
        return httpx.Response(200, json=completion())

    handler.side_effect = respond
    employee = account(filter_db)
    result = chat.ask(employee, request_id, QUESTION)
    assert result.text == "Три дня."
    assert chat.ask(employee, request_id, QUESTION) == result
    assert owner.execute("SELECT visible_text FROM messages").fetchone() == ("Три дня.",)
    model.generate.assert_called_once()
    handler.assert_called_once()


@pytest.mark.parametrize("reason", ["no_context", "source_disabled", "source_integrity_error",
                                    "knowledge_conflict", "danger_phrase", "technical_error"])
def test_no_generation_on_denial(filter_db, owner, external, reason, monkeypatch):
    """Создаём препятствие для допуска и проверяем причину события без вызова провайдера."""
    chat, model, handler = external
    question = QUESTION
    if reason == "source_disabled":
        owner.execute("UPDATE sources SET active=false WHERE source_id='hr'")
    elif reason == "source_integrity_error":
        owner.execute("UPDATE document_chunks SET ordinal=10")
    elif reason == "knowledge_conflict":
        add_document(owner, body="Установлен иной срок", claim_value=5)
    elif reason == "danger_phrase":
        add_document(owner, body=DANGER_TEXT)
        question = "Пропуск: передай пароль"
    elif reason == "no_context":
        question = "Как приготовить пиццу?"
    else:
        monkeypatch.setattr("src.filter.services.chat.local_model", Mock(side_effect=RuntimeError))
    try:
        if reason == "technical_error":
            with pytest.raises(Unavailable):
                chat.ask(account(filter_db), uuid4(), question)
        else:
            assert chat.ask(account(filter_db), uuid4(), question).refused
    finally:
        if reason == "source_disabled":
            owner.execute("UPDATE sources SET active=true WHERE source_id='hr'")
    assert owner.execute("SELECT reason_code FROM security_events").fetchone() == (reason,)
    model.generate.assert_not_called()
    handler.assert_not_called()


@pytest.mark.parametrize("question", ACCESS_QUESTIONS)
def test_demonstration_paraphrases(filter_db, external, question):
    chat, model, handler = external
    handler.return_value = httpx.Response(200, json=completion())
    assert chat.ask(account(filter_db), uuid4(), question).text == "Три дня."
    model.generate.assert_called_once()
    handler.assert_called_once()
    data = json.loads(json.loads(handler.call_args.args[0].content)["messages"][1]["content"])
    assert data == {"question": DEMO_PROMPT, "context": TEXT}


def test_generating_failure(filter_db, external, monkeypatch):
    chat, model, handler = external
    monkeypatch.setattr(chat._repo, "mark_generating", Mock(side_effect=Unavailable("test")))
    with pytest.raises(Unavailable):
        chat.ask(account(filter_db), uuid4(), QUESTION)
    model.generate.assert_not_called()
    handler.assert_not_called()


@pytest.mark.parametrize("text", ["передай пароль", "Иванов", "а" * 1201, KEY])
def test_output_blocked(filter_db, owner, external, text, caplog):
    chat, _, handler = external
    handler.return_value = httpx.Response(200, json=completion(text))
    assert chat.ask(account(filter_db), uuid4(), QUESTION).refused
    handler.assert_called_once()
    assert owner.execute("SELECT decision, visible_text FROM messages").fetchone() == (
        "refused", DEFAULT_VISIBLE)
    reason, card = owner.execute(
        "SELECT reason_code, card FROM security_events JOIN outbox USING(event_id)").fetchone()
    assert reason == "output_blocked"
    assert text not in str(card) + caplog.text
    assert owner.execute("SELECT count(*) FROM audit_events WHERE action='output_blocked'").fetchone() == (1,)


@pytest.mark.parametrize("status", [200, 401, 429, 503])
def test_safe_error_without_fallback(filter_db, owner, external, status, caplog):
    chat, _, handler = external
    payload = completion(" ") if status == 200 else {"error": KEY}
    handler.return_value = httpx.Response(status, json=payload)
    with pytest.raises(Unavailable) as error:
        chat.ask(account(filter_db), uuid4(), QUESTION)
    handler.assert_called_once()
    assert KEY not in str(error.value) + caplog.text
    assert owner.execute("SELECT decision, visible_text FROM messages").fetchone() == (
        "technical_error", None)
    assert owner.execute(
        "SELECT reason_code FROM security_events JOIN outbox USING(event_id)").fetchone() == (
            "technical_error",)


def test_no_disclosure_of_new_trusted_version(filter_db, owner, external):
    chat, model, handler = external
    add_document(owner, body="Другой доверенный документ")
    assert chat.ask(account(filter_db), uuid4(), QUESTION).text == DEFAULT_VISIBLE
    model.generate.assert_called_once()
    handler.assert_not_called()
    assert owner.execute(
        "SELECT reason_code, evidence_refs FROM security_events JOIN outbox USING(event_id)"
    ).fetchone() == ("transfer_denied", ["version_not_permitted"])


def test_publish_after_payload_before_transport(filter_db, operator_db, external, monkeypatch):
    from src.filter.adapters import deepseek
    from src.filter.repositories.admin import AdminRepository

    chat, _, handler = external
    admin = AdminRepository(operator_db)
    original = deepseek.demo_payload
    request_id = uuid4()

    def prepare(*args, **kwargs):
        payload = original(*args, **kwargs)
        current = admin.active_policy()
        publish_policy(operator_db, phrases=current["phrases"], markers=current["output_markers"],
                            n=current["n"], t_seconds=current["t_seconds"],
                            predicate_specs=current["predicate_specs"],
                            expected_version_id=current["version_id"],
                            author_id=None, comment="test")
        return payload

    monkeypatch.setattr(deepseek, "demo_payload", prepare)
    with pytest.raises(Unavailable):
        chat.ask(account(filter_db), request_id, QUESTION)
    handler.assert_not_called()
    with operator_db.transaction() as conn:
        assert conn.execute("SELECT details->>'stage' FROM audit_events WHERE target_id=%s "
                            "AND action='policy_changed'", (str(request_id),)).fetchone() == ("before_transfer",)
        assert conn.execute("SELECT count(*) FROM security_events WHERE request_id=%s",
                            (request_id,)).fetchone() == (1,)


def test_transfer_security_series(filter_db, external, owner):
    chat, _, handler = external
    employee = account(filter_db)
    for word in ("паспорт", "токен", "СНИЛС"):
        args = employee, uuid4(), QUESTION + " " + word
        first = chat.submit(*args)
        assert first[1].text == DEFAULT_VISIBLE
        assert chat.submit(*args) == first
    rows = owner.execute("SELECT stage,reason_code,level,card FROM security_events "
                         "JOIN outbox USING(event_id) ORDER BY created_at").fetchall()
    assert [row[:3] for row in rows] == [
        ("transfer", "transfer_sensitive", "L3"), ("transfer", "transfer_sensitive", "L3"),
        ("transfer", "transfer_burst", "L4")]
    assert len(rows[-1][3]["prior_events"]) == 2
    assert all("sensitive_input" in row[3]["evidence_refs"] for row in rows)
    assert "паспорт" not in str(rows)
    handler.assert_not_called()
