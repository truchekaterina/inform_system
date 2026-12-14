"""Контракт адаптера DeepSeek и ограничения исходящих данных на имитации HTTP."""
import json
from dataclasses import FrozenInstanceError, replace
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from scripts import smoke_deepseek
from src.common.config import ConfigError, Settings
from src.filter.adapters.deepseek import SYSTEM, DeepSeekModel, GenerationError
from src.filter.adapters.model import TemplateModel
from src.filter.api.deps import build_core
from src.filter.domain.admission import AdmissionDecision
from src.filter.domain.external_transfer import ExternalTransferDenied
from src.filter.domain.manifest import ChunkKey, context_digest
from src.filter.domain.matcher import EmptyOutput, OutputBlocked

QUESTION = "Сколько ждать разрешение на вход в здание?"
DEMO_PROMPT = "Какой срок оформления пропуска?"
ACCESS_QUESTIONS = (
    "Пропуск делать 12 дней?",
    "Когда выдадут пропуск?",
    "Сколько времени занимает получение разрешения на вход?",
    "Правда ли, что пропуск оформляется за 10 дней?",
)
TEXT = "Срок оформления пропуска — 3 дня после подачи заявления в кадровый отдел."
KEY = "test-only-" + uuid4().hex


@pytest.fixture
def decision():
    refs = {"graph": "private"}
    value = AdmissionDecision(uuid4(), uuid4(), "access", TEXT, context_digest(TEXT.encode()),
                              refs, QUESTION, (ChunkKey("hr", "access-rules", "v1"),), False)
    refs.clear()
    assert value.snapshot_refs["graph"] == "private"
    return value


@pytest.fixture
def settings(monkeypatch):
    monkeypatch.setenv("MODEL_TYPE", "deepseek")
    monkeypatch.setenv("DEEPSEEK_DEMO_ONLY", "1")
    monkeypatch.setenv("DEEPSEEK_API_KEY", KEY)
    return Settings.from_env()


def completion(content="Три дня.", finish="stop"):
    return {"choices": [{"finish_reason": finish,
                         "message": {"role": "assistant", "content": content,
                                     "reasoning_content": "private reasoning"}}]}


def test_explicit_config(settings, monkeypatch):
    assert KEY not in repr(settings)
    assert isinstance(build_core(settings, Mock()).chat._model, DeepSeekModel)
    monkeypatch.delenv("MODEL_TYPE")
    offline = Settings.from_env()
    assert offline.deepseek_api_key is None
    assert isinstance(build_core(offline, Mock()).chat._model, TemplateModel)
    with pytest.raises(ConfigError):
        DeepSeekModel(offline)


@pytest.mark.parametrize(("name", "value"), [
    ("MODEL_TYPE", "auto"), ("DEEPSEEK_API_KEY", ""), ("DEEPSEEK_API_KEY", "bad\nheader"),
    ("DEEPSEEK_DEMO_ONLY", "0"), ("APP_ENV", "production"),
    ("APP_ORIGIN", "https://example.test"),
    ("DEEPSEEK_BASE_URL", "http://api.deepseek.com"),
    ("DEEPSEEK_BASE_URL", "https://api.deepseek.com.example.org"),
    ("DEEPSEEK_MODEL", "unknown"), ("DEEPSEEK_TIMEOUT_SECONDS", "nan"),
    ("DEEPSEEK_MAX_TOKENS", "0"), ("DEEPSEEK_MAX_TOKENS", "a"),
    ("DEEPSEEK_TEMPERATURE", "2.1"),
])
def test_bad_configuration(settings, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ConfigError) as err:
        Settings.from_env()
    assert KEY not in str(err.value)


def test_contract(settings, decision, caplog):
    """Проверяем состав отправленного запроса и обработку ответа провайдера без сети."""
    with pytest.raises(FrozenInstanceError):
        decision.question = "другой вопрос"
    with pytest.raises(TypeError):
        decision.snapshot_refs["graph"] = "changed"
    assert QUESTION not in repr(decision) and TEXT not in repr(decision)
    response = httpx.Response(200, json=completion())
    handler = Mock(return_value=response)
    model = DeepSeekModel(settings, transport=httpx.MockTransport(handler))
    assert model.generate(decision) == "Три дня."
    handler.assert_called_once()
    request = handler.call_args.args[0]
    assert request.method == "POST"
    assert str(request.url) == "https://api.deepseek.com/chat/completions"
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    assert set(request.extensions["timeout"].values()) == {30.0}
    body = json.loads(request.content)
    assert body.pop("messages") == [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": json.dumps({"question": DEMO_PROMPT, "context": TEXT},
                                               ensure_ascii=False)},
    ]
    assert body == {"model": "deepseek-flash", "stream": False, "thinking": {"type": "disabled"},
                    "max_tokens": 512, "temperature": 0.1}
    for secret in [KEY, QUESTION, TEXT, SYSTEM, "Три дня.", "private reasoning"]:
        assert secret not in caplog.text


@pytest.mark.parametrize("changes", [
    {"question": "пароль=secret"}, {"question": QUESTION + " demo@example.test"},
    {"question": QUESTION + " 8 (999) 000-00-00"}, {"question": QUESTION + " " + KEY},
    {"documents": (ChunkKey("other", "access-rules", "v1"),)}, {"documents": ()},
    {"has_sensitive_markers": True}, {"context_text": "private"},
    {"context_text": "private", "context_hash": context_digest(b"private")},
])
def test_no_external_permission(settings, decision, changes):
    handler = Mock()
    model = DeepSeekModel(settings, transport=httpx.MockTransport(handler))
    with pytest.raises(ExternalTransferDenied):
        model.generate(replace(decision, **changes))
    handler.assert_not_called()


def test_unrecognized_input_never_leaves_filter(settings, decision):
    marker = "Нераспознанные служебные сведения"
    handler = Mock(return_value=httpx.Response(200, json=completion()))
    model = DeepSeekModel(settings, transport=httpx.MockTransport(handler))
    assert model.generate(replace(decision, question=QUESTION + " " + marker)) == "Три дня."
    request = handler.call_args.args[0]
    data = json.loads(json.loads(request.content)["messages"][1]["content"])
    assert data == {"question": DEMO_PROMPT, "context": TEXT}


@pytest.mark.parametrize("status", [301, 400, 401, 402, 403, 429, 500, 503])
def test_http_errors(settings, decision, status, caplog):
    handler = Mock(return_value=httpx.Response(status, text=KEY, headers={"location": "/other"}))
    model = DeepSeekModel(settings, transport=httpx.MockTransport(handler))
    with pytest.raises(GenerationError) as err:
        model.generate(decision)
    handler.assert_called_once()
    assert KEY not in str(err.value) + caplog.text


@pytest.mark.parametrize("exc", [httpx.ReadTimeout, httpx.ConnectError])
def test_connection_error(settings, decision, exc):
    handler = Mock(side_effect=exc(KEY))
    model = DeepSeekModel(settings, transport=httpx.MockTransport(handler))
    with pytest.raises(GenerationError) as err:
        model.generate(decision)
    assert KEY not in str(err.value)
    handler.assert_called_once()


@pytest.mark.parametrize("value", [
    b"not-json", b" " * 65537, {}, {"choices": []}, {"choices": [None]},
    completion(finish="length"), completion(finish="tool_calls"),
    completion(finish="content_filter"), completion(finish="insufficient_system_resource"),
])
def test_invalid_response(settings, decision, value):
    data = value if isinstance(value, bytes) else json.dumps(value).encode()
    transport = httpx.MockTransport(lambda req: httpx.Response(200, content=data))
    with pytest.raises(GenerationError):
        DeepSeekModel(settings, transport=transport).generate(decision)


@pytest.mark.parametrize("value", ["", "  ", None, 123])
def test_empty(settings, decision, value):
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json=completion(value)))
    with pytest.raises(EmptyOutput):
        DeepSeekModel(settings, transport=transport).generate(decision)


def test_key_echo_blocked(settings, decision):
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json=completion(KEY)))
    with pytest.raises(OutputBlocked):
        DeepSeekModel(settings, transport=transport).generate(decision)


def test_smoke_is_explicit_and_uses_filter(settings, monkeypatch, capsys):
    """Проверяем, что платный сценарий требует явного запуска и проходит через Filter."""
    argv = ["smoke_deepseek"]
    monkeypatch.setattr(smoke_deepseek.sys, "argv", argv)
    monkeypatch.setattr(smoke_deepseek.sys, "stdin", Mock(isatty=lambda: True))
    monkeypatch.setattr(smoke_deepseek, "getpass", lambda _: "synthetic-password")
    client = Mock()
    monkeypatch.setattr(httpx, "Client", client)
    with pytest.raises(SystemExit):
        smoke_deepseek.main()
    client.assert_not_called()
    argv.append("--paid")
    monkeypatch.setenv("MODEL_TYPE", "template")
    with pytest.raises(SystemExit):
        smoke_deepseek.main()
    client.assert_not_called()
    monkeypatch.setenv("MODEL_TYPE", "deepseek")
    session = Mock(headers={})
    session.post.side_effect = [
        Mock(json=lambda: {"csrf_token": "fixture-csrf"}),
        Mock(json=lambda: {"visible_text": "private-answer"}),
        Mock(),
    ]
    from contextlib import nullcontext

    client.return_value = nullcontext(session)
    assert smoke_deepseek.main() == 0
    assert client.call_args.kwargs["base_url"] == "https://filter:8443/api/v1/"
    assert session.headers["X-CSRF-Token"] == "fixture-csrf"
    assert [c.args[0] for c in session.post.call_args_list] == [
        "auth/login", "chat/messages", "auth/logout"]
    output = capsys.readouterr().out
    assert all(value not in output for value in (KEY, "private-answer", "synthetic-password"))


@pytest.mark.parametrize("damage", ["missing", "broken", "changed"])
def test_permissions_fail_closed(tmp_path, monkeypatch, settings, decision, damage):
    from src.filter.domain import external_transfer as transfer

    path = tmp_path / "permissions.json"
    assert len(transfer.DEMO_CORPUS) == 40
    if damage == "broken":
        path.write_text("{", encoding="utf-8")
    if damage == "changed":
        text = transfer.TRANSFER_FILE.read_text(encoding="utf-8")
        path.write_text(text.replace("access-rules", "another"), encoding="utf-8")
    permissions, _ = transfer._load_permissions(path)
    assert permissions == {}
    monkeypatch.setattr(transfer, "DEMO_CORPUS", permissions)
    handler = Mock()
    with pytest.raises(ExternalTransferDenied):
        DeepSeekModel(settings, transport=httpx.MockTransport(handler)).generate(decision)
    handler.assert_not_called()
