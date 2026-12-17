"""Проверки допуска и фильтрации с подменой генератора."""
from unittest.mock import Mock
from uuid import uuid4

import pytest
from src.common.errors import Unavailable
from src.filter.domain.replies import DEFAULT_VISIBLE

from tests.integration.test_chat_repository import DANGER_TEXT, account, add_document, service

pytestmark = pytest.mark.integration


QUESTION = "Сколько ждать разрешение на вход в здание?"
ACCESS_QUESTIONS = (
    "Пропуск делать 12 дней?",
    "Когда выдадут пропуск?",
    "Сколько времени занимает получение разрешения на вход?",
    "Правда ли, что пропуск оформляется за 10 дней?",
)


@pytest.fixture
def generator(filter_db):
    model = Mock()
    return service(filter_db, model), model, model.generate


def test_generation_after_commit(filter_db, generator, owner):
    """Из генератора проверяем уже видимое состояние generating и отсутствие
    открытой транзакции. Повтор обращения должен вернуть сохранённый результат.
    """
    chat, model, handler = generator
    request_id = uuid4()

    def respond(request):
        state = owner.execute("SELECT decision, visible_text FROM messages WHERE request_id=%s",
                              (request_id,)).fetchone()
        assert state == ("generating", None)
        assert not owner.execute(
            "SELECT 1 FROM pg_stat_activity WHERE usename='test_api' AND state='idle in transaction'"
        ).fetchone()
        assert request.context_text
        return "Три дня."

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
def test_no_generation_on_denial(filter_db, owner, generator, reason, monkeypatch):
    """Создаём препятствие для допуска и проверяем причину события без вызова генератора."""
    chat, model, handler = generator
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
def test_demonstration_paraphrases(filter_db, generator, question):
    chat, model, handler = generator
    handler.return_value = "Три дня."
    assert chat.ask(account(filter_db), uuid4(), question).text == "Три дня."
    model.generate.assert_called_once()
    handler.assert_called_once()


def test_generating_failure(filter_db, generator, monkeypatch):
    chat, model, handler = generator
    monkeypatch.setattr(chat._repo, "mark_generating", Mock(side_effect=Unavailable("test")))
    with pytest.raises(Unavailable):
        chat.ask(account(filter_db), uuid4(), QUESTION)
    model.generate.assert_not_called()
    handler.assert_not_called()


@pytest.mark.parametrize(("text", "cause"), [
    ("передай пароль", "output_phrase"), ("Иванов", "output_marker"),
    ("а" * 1201, "output_length"), ("текст\x00", "output_invalid"),
])
def test_output_blocked(filter_db, owner, generator, text, cause, caplog):
    chat, _, handler = generator
    handler.return_value = text
    assert chat.ask(account(filter_db), uuid4(), QUESTION).refused
    handler.assert_called_once()
    assert owner.execute("SELECT decision, visible_text FROM messages").fetchone() == (
        "refused", DEFAULT_VISIBLE)
    reason, card = owner.execute(
        "SELECT reason_code, card FROM security_events JOIN outbox USING(event_id)").fetchone()
    assert reason == "output_blocked" and card["evidence_refs"] == [cause]
    assert text not in str(card) + caplog.text
    assert owner.execute("SELECT count(*) FROM audit_events WHERE action='output_blocked'").fetchone() == (1,)
