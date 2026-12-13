"""Проверка сценария ручной генерации с имитацией взаимодействия вместо платного запроса."""
import json
from unittest.mock import Mock

import httpx
import pytest
from scripts import smoke_deepseek as smoke


@pytest.mark.parametrize("args, mode, tty", [
    ([], "deepseek", True), (["--p"], "deepseek", True),
    (["--paid"], "template", True), (["--paid"], "deepseek", False),
])
def test_requires_explicit_opt_in(monkeypatch, args, mode, tty):
    monkeypatch.setattr(smoke.sys, "argv", ["smoke", *args])
    monkeypatch.setattr(smoke.sys.stdin, "isatty", lambda: tty)
    monkeypatch.setattr(smoke.Settings, "from_env", lambda: Mock(model_type=mode))
    client = Mock(side_effect=AssertionError)
    monkeypatch.setattr(httpx, "Client", client)
    with pytest.raises(SystemExit) as exc:
        smoke.main()
    assert exc.value.code
    client.assert_not_called()


@pytest.mark.parametrize("reply", ["Три дня.", smoke.DEFAULT_VISIBLE, " ", None, 503])
def test_smoke_filter_flow(monkeypatch, reply, capsys):
    """Прослеживаем запросы сценария через подменённый клиент Filter."""
    paths = []

    def respond(request):
        assert request.url.host == "filter" and request.url.scheme == "https"
        assert request.headers["Origin"] == "https://localhost:8443"
        paths.append(request.url.path)
        if paths[-1] == "/api/v1/auth/login":
            assert json.loads(request.content) == {"login": "employee", "password": "test-only"}
            return httpx.Response(200, json={"csrf_token": "csrf"})
        assert request.headers["X-CSRF-Token"] == "csrf"
        if paths[-1] == "/api/v1/chat/messages":
            assert json.loads(request.content) == {"question": "Какой срок оформления пропуска?"}
            return httpx.Response(503 if reply == 503 else 201, json={"visible_text": reply})
        return httpx.Response(204)

    monkeypatch.setattr(smoke.sys, "argv", ["smoke", "--paid"])
    monkeypatch.setattr(smoke.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(smoke, "getpass", lambda prompt: "test-only")
    monkeypatch.setattr(smoke.Settings, "from_env", lambda: Mock(
        model_type="deepseek", app_origin="https://localhost:8443",
        deepseek_timeout_seconds=30, ca_file=None))
    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(
        transport=httpx.MockTransport(respond), **kw))
    if reply == "Три дня.":
        assert smoke.main() == 0
    else:
        with pytest.raises(httpx.HTTPStatusError if reply == 503 else SystemExit):
            smoke.main()
    assert paths == ["/api/v1/auth/login", "/api/v1/chat/messages", "/api/v1/auth/logout"]
    output = capsys.readouterr().out
    assert "test-only" not in output and "Три дня." not in output
