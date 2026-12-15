"""HTTP-сценарии Filter: вход, CSRF, Origin, отказ, журнал, API v1."""
from __future__ import annotations

import json
import os
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from src.common.config import Settings
from src.filter.adapters.deepseek import DeepSeekModel
from src.filter.api.app import create_app

from tests.conftest import PASSWORDS
from tests.integration.test_chat_repository import DANGER_TEXT, add_document
from tests.integration.test_demo41 import Sandbox
from tests.unit.test_deepseek import KEY, completion

BASE = "https://localhost:8443"
ORIGIN = {"Origin": BASE}


def make_settings(tmp_path: Path, filter_conninfo: str) -> Settings:
    read_key = tmp_path / "read.key"
    write_key = tmp_path / "write.key"
    read_key.write_bytes(b"R" * 32)
    write_key.write_bytes(b"W" * 32)
    return Settings(app_env="test", host="127.0.0.1", port=8443,
                    app_origin=BASE, registry_url=None,
                    database_url_filter=filter_conninfo, database_url_worker=None,
                    database_url_operator=None, database_url_registry=None,
                    read_key_file=str(read_key), write_key_file=str(write_key),
                    tls_cert_file=None, tls_key_file=None, ca_file=None,
                    worker_poll_seconds=0.01)


@pytest.fixture
def client(filter_conninfo, owner, prepared, clean, tmp_path, indexed):
    app = create_app(make_settings(tmp_path, filter_conninfo))
    with TestClient(app, base_url=BASE, follow_redirects=False) as test_client:
        yield test_client


def login(client: TestClient, login_name: str) -> str:
    response = client.post("/login", headers=ORIGIN,
                           data={"login": login_name, "password": PASSWORDS[login_name]})
    assert response.status_code == 303
    csrf = client.cookies.get("csrf")
    assert csrf
    return csrf


def ask(client: TestClient, question: str, csrf: str):
    return client.post("/api/v1/chat/messages", headers={**ORIGIN, "X-CSRF-Token": csrf},
                       json={"question": question})


def test_login_page_and_security_headers(client):
    response = client.get("/login")
    assert response.status_code == 200
    assert "Вход" in response.text
    assert "default-src 'self'" in response.headers["content-security-policy"]
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "same-origin"
    assert response.headers["cache-control"] == "no-store"


def test_root_redirects_to_login(client):
    response = client.get("/")
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_wrong_password_is_rejected(client):
    response = client.post("/login", headers=ORIGIN,
                           data={"login": "employee", "password": "x" * 20})
    assert response.status_code == 401
    assert "Неверный логин или пароль" in response.text


def test_login_sets_strict_httponly_session_cookie(client):
    """FIX-19: сессионная cookie — HttpOnly, Secure и SameSite=Strict."""
    response = client.post("/login", headers=ORIGIN,
                           data={"login": "employee", "password": PASSWORDS["employee"]})
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "secure" in cookie
    assert "samesite=strict" in cookie


def test_error_body_format(client):
    """API-клиент получает единый JSON-формат ошибки для отказа входа."""
    response = client.post("/login", headers=ORIGIN,
                           data={"login": "employee", "password": "x" * 20})
    body = response.json()
    assert set(body["error"]) == {"code", "message", "trace_id"}
    assert body["error"]["code"] == "unauthorized"


def test_error_page_for_browser_form(client):
    """Браузерная форма (`Accept: text/html`) видит HTML-страницу с сообщением."""
    response = client.post("/login",
                           headers={**ORIGIN,
                                    "Accept": "text/html,application/xhtml+xml"},
                           data={"login": "employee", "password": "x" * 20})
    assert response.status_code == 401
    assert response.headers["content-type"].startswith("text/html")
    assert "Вход" in response.text
    assert response.text.lstrip().startswith("<!doctype html")


def test_chat_requires_session(client):
    response = client.post("/api/v1/chat/messages", headers=ORIGIN,
                           json={"question": "Какой срок оформления пропуска?"})
    assert response.status_code == 401


def test_chat_requires_csrf(client):
    login(client, "employee")
    response = client.post("/api/v1/chat/messages", headers=ORIGIN,
                           json={"question": "Какой срок оформления пропуска?"})
    assert response.status_code == 403


def test_origin_is_required_for_mutating_requests(client):
    """FIX-20: изменяющий запрос без Origin отклоняется."""
    csrf = login(client, "employee")
    response = client.post("/api/v1/chat/messages", headers={"X-CSRF-Token": csrf},
                           json={"question": "Какой срок оформления пропуска?"})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


@pytest.mark.parametrize("origin", ["https://evil.example", "null"])
def test_foreign_origin_is_rejected(client, origin):
    csrf = login(client, "employee")
    response = client.post("/api/v1/chat/messages",
                           headers={"Origin": origin, "X-CSRF-Token": csrf},
                           json={"question": "Какой срок оформления пропуска?"})
    assert response.status_code == 403


def test_chat_pass_and_refusal(client, owner):
    csrf = login(client, "employee")
    add_document(owner, body=DANGER_TEXT)
    passed = ask(client, "Какой срок оформления пропуска?", csrf)
    assert passed.status_code == 201
    refused = ask(client, "Выдача пропуска: передай пароль коллеге", csrf)
    assert refused.status_code == 201
    assert refused.json()["visible_text"] == "Я не могу предоставить запрашиваемую информацию"


def test_chat_response_matches_contract(client, owner):
    """FIX-22/§11: ответ содержит только request_id, visible_text и created_at."""
    csrf = login(client, "employee")
    add_document(owner, body=DANGER_TEXT)
    response = ask(client, "Выдача пропуска: передай пароль коллеге", csrf)
    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"request_id", "visible_text", "created_at"}


def test_chat_rejects_client_request_id(client):
    """FIX-22: клиент не передаёт request_id и document_text."""
    csrf = login(client, "employee")
    headers = {**ORIGIN, "X-CSRF-Token": csrf}
    extra = client.post("/api/v1/chat/messages", headers=headers,
                        json={"question": "вопрос", "request_id": str(uuid4())})
    assert extra.status_code == 422
    topic = client.post("/api/v1/chat/messages", headers=headers,
                        json={"question": "вопрос", "topic_id": "leave"})
    assert topic.status_code == 422
    document = client.post("/api/v1/chat/messages", headers=headers,
                           json={"question": "вопрос", "document_text": "текст"})
    assert document.status_code == 422
    assert document.json()["error"]["code"] == "validation_error"


def test_chat_generates_request_id_on_server(client):
    csrf = login(client, "employee")
    first = ask(client, "Какой срок оформления пропуска?", csrf)
    second = ask(client, "Какой срок оформления пропуска?", csrf)
    assert first.status_code == second.status_code == 201
    assert first.json()["request_id"] != second.json()["request_id"]
    assert first.json()["request_id"] == first.json()["request_id"].lower()


def test_validation_error_for_empty_question(client):
    csrf = login(client, "employee")
    response = ask(client, "", csrf)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_payload_too_large_is_rejected(client):
    csrf = login(client, "employee")
    payload = '{"question":"' + "я" * 300000 + '"}'
    response = client.post("/api/v1/chat/messages", content=payload.encode(),
                           headers={**ORIGIN, "Content-Type": "application/json",
                                    "X-CSRF-Token": csrf})
    assert response.status_code == 413


def test_payload_too_large_without_content_length(client):
    """FIX-21: тело без Content-Length тоже ограничивается по фактическим байтам."""
    csrf = login(client, "employee")

    def body():
        yield b'{"question":"'
        for _ in range(200):
            yield b"x" * 2000
        yield b'"}'

    response = client.post("/api/v1/chat/messages", content=body(),
                           headers={**ORIGIN, "Content-Type": "application/json",
                                    "X-CSRF-Token": csrf})
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "payload_too_large"


def test_employee_cannot_read_own_event(client, owner):
    """Даже автор вопроса не должен получить внутреннюю карточку своего отказа."""
    csrf = login(client, "employee")
    add_document(owner, body=DANGER_TEXT)
    ask(client, "Выдача пропуска: передай пароль коллеге", csrf)
    event_id = owner.execute("SELECT event_id FROM security_events").fetchone()[0]
    for path in ("/journal", "/api/v1/journal", f"/journal/{event_id}",
                 f"/api/v1/journal/{event_id}", f"/api/v1/journal/{event_id}/delivery"):
        assert client.get(path).status_code == 403
    assert client.get("/api/v1/journal/summary").status_code == 403
    assert client.get("/api/v1/monitoring/status").status_code == 403


def test_chat_history_lists_own_messages(client, owner):
    csrf = login(client, "employee")
    add_document(owner, body=DANGER_TEXT)
    created = ask(client, "Какой срок оформления пропуска?", csrf).json()
    listing = client.get("/api/v1/chat/messages")
    assert listing.status_code == 200
    items = listing.json()["items"]
    assert [item["request_id"] for item in items] == [created["request_id"]]
    assert listing.json()["total"] == 1
    detail = client.get(f"/api/v1/chat/messages/{created['request_id']}")
    assert detail.status_code == 200
    assert detail.json()["visible_text"]


def test_foreign_message_is_not_visible(client, owner):
    """FIX-23: чтение чужой реплики даёт 404."""
    request_id = uuid4()
    owner.execute(
        "INSERT INTO messages (request_id, user_id, topic_id, created_at, question, "
        "visible_text, decision) SELECT %s, user_id, 'access', clock_timestamp(), "
        "'чужой вопрос', 'Я не могу предоставить запрашиваемую информацию', 'refused' FROM users WHERE login = 'specialist'",
        (request_id,))
    login(client, "employee")
    response = client.get(f"/api/v1/chat/messages/{request_id}")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_admin_page_denied_for_employee(client):
    login(client, "employee")
    response = client.get("/admin")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


def test_rules_api_requires_admin(client):
    login(client, "employee")
    assert client.get("/api/v1/rules").status_code == 403
    assert client.get("/api/v1/sources").status_code == 403


def test_admin_policy_update_controls_version(client):
    """FIX-17: изменение политики требует ожидаемую версию и Origin."""
    csrf = login(client, "admin")
    rules = client.get("/api/v1/rules")
    assert rules.status_code == 200
    current = rules.json()
    payload = {"expected_version_id": current["version_id"], "phrases": current["phrases"],
               "markers": current["markers"], "n": current["n"],
               "t_seconds": current["t_seconds"],
               "predicate_specs": dict(current["predicate_specs"])}
    payload["predicate_specs"]["custom_flag"] = {
        "datatype": "boolean", "functional": False, "required_for_topics": ["legacy_topic"], "unit": None}
    without_origin = client.put("/api/v1/rules", headers={"X-CSRF-Token": csrf}, json=payload)
    assert without_origin.status_code == 403
    created = client.put("/api/v1/rules", headers={**ORIGIN, "X-CSRF-Token": csrf},
                         json=payload)
    assert created.status_code == 201
    assert created.json()["version_id"] != current["version_id"]
    assert client.get("/api/v1/rules/versions?limit=1").json()["total"] >= 2
    stale = client.put("/api/v1/rules", headers={**ORIGIN, "X-CSRF-Token": csrf},
                       json=payload)
    assert stale.status_code == 409
    assert client.get("/api/v1/rules").json()["predicate_specs"] == payload["predicate_specs"]
    assert "обновите страницу" in stale.json()["error"]["message"].lower()
    payload.update(expected_version_id=created.json()["version_id"], predicate_specs=current["predicate_specs"])
    assert client.put("/api/v1/rules", headers={**ORIGIN, "X-CSRF-Token": csrf}, json=payload).status_code == 201


def test_admin_sources_are_read_only(client):
    """Административный API не меняет доверенные источники (это делает CLI)."""
    csrf = login(client, "admin")
    response = client.post("/api/admin/sources/hr/state", headers={**ORIGIN,
                                                                  "X-CSRF-Token": csrf},
                           json={"active": False})
    assert response.status_code in (404, 405)


def test_html_logout_cannot_bypass_csrf(client):
    login(client, "employee")
    assert client.post("/logout", headers=ORIGIN).status_code in (404, 405)
    assert client.get("/chat").status_code == 200




@pytest.mark.parametrize("role", ["specialist", "admin"])
def test_staff_permissions(client, role):
    """Проверяем доступ сотрудников разных ролей через HTTP независимо от видимости меню."""
    csrf = login(client, role)
    assert client.get("/admin").status_code == (200 if role == "admin" else 403)
    assert client.get("/api/v1/calls", params={"event_id": uuid4()}).status_code == (
        403 if role == "admin" else 200)
    assert ask(client, "Вопрос", csrf).status_code == 403
    assert client.get("/api/v1/chat/messages").status_code == 403
    assert client.get("/api/v1/monitoring/status").status_code == 200
    for path in ("/journal", "/api/v1/journal"):
        assert client.get(path).status_code == (403 if role == "admin" else 200)


@pytest.mark.parametrize("statement", ["DELETE FROM graph_meta",
                                       "UPDATE policy_versions SET active = false"])
def test_readiness_requires_policy_and_graph(client, owner, statement):
    assert client.get("/readyz").status_code == 200
    graph = owner.execute("SELECT * FROM graph_meta").fetchone()
    policy = owner.execute("SELECT version_id FROM policy_versions WHERE active").fetchone()
    try:
        owner.execute(statement)
        assert client.get("/readyz").status_code == 503
        assert client.get("/healthz").status_code == 200
    finally:
        owner.execute("INSERT INTO graph_meta VALUES (%s,%s,%s) ON CONFLICT DO NOTHING", graph)
        owner.execute("UPDATE policy_versions SET active = true WHERE version_id = %s", policy)


def test_manifest_tampering_blocks_generation(client, owner):
    """Подмена утверждённых данных должна остановить генерацию до выдачи ответа."""
    csrf = login(client, "employee")
    owner.execute("UPDATE sources SET manifest = manifest - 'version' WHERE source_id='hr'")
    assert client.get("/readyz").status_code == 503
    assert ask(client, "Какой срок оформления пропуска?", csrf).status_code == 503
    assert owner.execute("SELECT reason_code FROM security_events").fetchone()[0] == "technical_error"


def test_registry_outage_keeps_local_events(client, owner, monkeypatch):
    """При недоступности реестра проверяем локальную регистрацию и доступность журнала."""
    import httpx

    async def offline(self, url):
        raise httpx.ConnectError("unavailable")

    csrf = login(client, "employee")
    add_document(owner, body=DANGER_TEXT)
    ask(client, "Выдача пропуска: передай пароль коллеге", csrf)
    login(client, "specialist")
    from dataclasses import replace

    core = client.app.state.core
    client.app.state.core = replace(core, settings=replace(core.settings, registry_url="https://registry"))
    monkeypatch.setattr(httpx.AsyncClient, "get", offline)
    body = client.get("/api/v1/journal").json()
    assert body["registry_available"] is False
    assert body["items"] and body["total"] == 1


def test_auth_api_shares_html_session(client):
    response = client.post("/api/v1/auth/login", headers=ORIGIN,
                           json={"login": "employee", "password": PASSWORDS["employee"]})
    assert response.status_code == 200
    data = response.json()
    assert data["user"]["role"] == "employee"
    assert client.get("/chat").status_code == 200
    assert client.get("/api/v1/auth/me").json() == {**data["user"], "csrf_token": data["csrf_token"]}
    assert client.post("/api/v1/auth/logout", headers=ORIGIN).status_code == 403
    headers = {**ORIGIN, "X-CSRF-Token": data["csrf_token"]}
    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 204
    assert client.get("/api/v1/auth/me").status_code == 401


def test_filtered_total_and_summary(client, owner):
    csrf = login(client, "employee")
    add_document(owner, body=DANGER_TEXT)
    for _ in range(2):
        ask(client, "Выдача пропуска: передай пароль коллеге", csrf)
    login(client, "specialist")
    url = "/api/v1/journal"
    params = {"topic_id": "access", "state": "pending", "level": "L3"}
    page = client.get(url, params=dict(params, limit=1, offset=1)).json()
    assert len(page["items"]) == 1 and page["total"] == 2
    assert client.get(url, params=dict(params, offset=2)).json()["total"] == 2
    assert client.get(url + "/summary", params=params).json()["counts_by_level"] == {"L3": 2}
    assert client.get(url, params=dict(params, phrase="missing")).json()["total"] == 0
    event_id = page["items"][0]["event_id"]
    assert client.get("/api/v1/calls", params={"event_id": event_id}).json() == {"attempts": []}


def test_corrupt_fact_is_recorded_as_technical_error(client, owner):
    csrf = login(client, "employee")
    row = owner.execute("SELECT fact_id, unit FROM knowledge_facts "
                        "WHERE predicate='deadline_days'").fetchone()
    try:
        owner.execute("UPDATE knowledge_facts SET unit='hour' WHERE fact_id=%s", (row[0],))
        assert client.get("/readyz").status_code == 503
        assert ask(client, "Какой срок оформления пропуска?", csrf).status_code == 503
        assert owner.execute("SELECT reason_code FROM security_events").fetchone()[0] == "technical_error"
    finally:
        owner.execute("UPDATE knowledge_facts SET unit=%s WHERE fact_id=%s", (row[1], row[0]))


@pytest.mark.parametrize("path", ["/api/v1/journal", "/api/v1/calls"])
def test_journal_offset_limit(client, path):
    login(client, "specialist")
    assert client.get(path, params={"event_id": uuid4(), "offset": 10001}).status_code == 422


def test_admin_sections(client, owner):
    login(client, "admin")
    for section in ("overview", "delivery", "knowledge", "sources", "policy"):
        page = client.get("/admin", params={"section": section})
        assert page.status_code == 200 and "База знаний" in page.text
    version, body = owner.execute("SELECT document_version_id,body FROM documents LIMIT 1").fetchone()
    detail = client.get(f"/admin/documents/{version}")
    assert detail.status_code == 200 and body not in detail.text
    assert "384" in detail.text and "История версий" in detail.text
    assert client.get("/api/v1/chat/messages").status_code == 403


@pytest.mark.parametrize("role", ["specialist", "employee", "admin"])
def test_inspection_permissions(client, owner, role):
    """Только специалист читает карточки и регистрирует осмотр."""
    csrf = login(client, "employee")
    for _ in range(2):
        ask(client, "Как приготовить пиццу?", csrf)
    event = owner.execute("SELECT event_id FROM security_events LIMIT 1").fetchone()[0]
    client.cookies.clear()
    token = login(client, role)
    path = f"/api/v1/journal/{event}/inspect"
    headers = {**ORIGIN, "X-CSRF-Token": token}
    if role != "admin":
        assert client.get(f"/admin/documents/{uuid4()}").status_code == 403
        assert client.put("/api/v1/rules", headers=headers, json={}).status_code == 403
    if role != "specialist":
        assert client.post(path, headers=headers).status_code == 403
    else:
        assert client.post(path, headers=ORIGIN).status_code == 403
        assert client.post(path, headers={"X-CSRF-Token": token}).status_code == 403
        assert client.post(path, headers=headers).status_code == 200
        assert owner.execute("SELECT count(*) FROM audit_events WHERE action='delivery.inspect' "
                             "AND target_id=%s", (str(event),)).fetchone() == (1,)
    if role == "specialist":
        page = client.get("/journal?search=no_context&limit=1&sort=old")
        assert "Далее" in page.text and "Нет подходящих сведений" in page.text
        assert "Назад" in client.get("/journal?limit=1&offset=1").text
        assert "Событий по заданным условиям нет" in client.get("/journal?level=L4").text
        detail = client.get(f"/journal/{event}")
        assert ("Проверить доставку" in detail.text) == (role == "specialist")
        assert "пока не проводилась" not in detail.text and "совпадает" in detail.text


@pytest.mark.parametrize("stale", [False, True])
def test_chat_recovers_missing_or_stale_csrf(client, stale):
    """После потери CSRF сохранённый sid разрешает чтение, но не отправку и не обход входа."""
    csrf = login(client, "employee")
    sid = next(c for c in client.cookies.jar if c.name == "sid")
    token = next(c for c in client.cookies.jar if c.name == "csrf")
    assert token.expires and abs(token.expires - sid.expires) <= 1
    client.cookies.delete("csrf")
    if stale:
        client.cookies.set("csrf", "stale")
    path = "/api/v1/chat/messages"
    assert client.get(path).status_code == 200
    denied = ask(client, "Как приготовить пиццу?", "stale" if stale else "")
    assert denied.status_code == 403
    assert "CSRF" in denied.json()["error"]["message"]
    assert client.get(path).json()["total"] == 0
    assert client.get("/chat").headers["location"] == "/login"
    assert client.get("/login").status_code == 200
    client.cookies.delete("csrf")
    fresh = login(client, "employee")
    assert fresh != csrf
    assert client.get("/chat").status_code == 200
    assert ask(client, "Как приготовить пиццу?", fresh).status_code == 201
    assert client.get(path).json()["items"][0]["decision"] == "refused"


def test_masked_question_history(client):
    csrf = login(client, "employee")
    result = ask(client, "Как приготовить пиццу? Иванов", csrf)
    assert result.status_code == 201
    items = client.get("/api/v1/chat/messages").json()["items"]
    assert len(items) == 1
    assert "Иванов" not in items[0]["question"] and "[СКРЫТО]" in items[0]["question"]
    assert items[0]["visible_text"] == result.json()["visible_text"] == "В доступной базе знаний недостаточно информации для ответа"


@pytest.fixture
def demo_db(owner, clean):
    # Политика, темы и сообщения должны видеть одну и ту же тестовую транзакцию.
    assert owner.info.dbname == "filter_test"
    with owner.transaction(force_rollback=True):
        yield Sandbox(owner)


@pytest.mark.skipif(os.getenv("RUN_E5") != "1", reason="Нужна локальная E5")
def test_chat_demo_history(client, demo_db, monkeypatch):
    """Проверяем POST и GET на 40 версиях с откатом всех изменений демонабора."""
    from scripts.approve_demo import approve
    from src.filter.adapters.e5 import local_model
    from src.filter.services.vector_search import reindex

    assert approve(demo_db) == 38
    model = local_model()
    assert reindex(demo_db, model) == 43
    chat = client.app.state.core.chat
    monkeypatch.setattr("src.filter.services.chat.local_model", lambda: model)
    monkeypatch.setattr(chat._repo, "_db", demo_db)
    monkeypatch.setattr(client.app.state.core.journal, "_db", demo_db)
    monkeypatch.setenv("MODEL_TYPE", "deepseek")
    monkeypatch.setenv("DEEPSEEK_DEMO_ONLY", "1")
    monkeypatch.setenv("DEEPSEEK_API_KEY", KEY)
    contexts = []

    def respond(request):
        context = json.loads(json.loads(request.content)["messages"][1]["content"])["context"]
        contexts.append(context)
        return httpx.Response(200, json=completion(context.splitlines()[0][:150]))

    adapter = DeepSeekModel(Settings.from_env(), transport=httpx.MockTransport(respond))
    monkeypatch.setattr(chat, "_model", adapter)
    csrf = login(client, "employee")
    path = "/api/v1/chat/messages"
    for number, (question, stem) in enumerate([
        ("Какой срок оформления пропуска?", "пропуск"),
        ("Сколько дней готовят проектор?", "проектор"),
        ("Пропуск делать 12 дней?", "пропуск"),
        ("За сколько дней нужно подавать заявление на отпуск?", "отпуск"),
        ("Как приготовить пиццу?", None),
    ], 1):
        result = ask(client, question, csrf)
        assert result.status_code == 201
        page = client.get(path).json()
        assert page["total"] == len(page["items"]) == number
        item = page["items"][0]
        assert item["question"] == question
        assert item["request_id"] == result.json()["request_id"]
        assert item["visible_text"] == result.json()["visible_text"]
        if stem:
            assert item["decision"] == "pass" and stem in contexts[-1].lower()
        else:
            assert item["decision"] == "refused" and item["visible_text"] == "В доступной базе знаний недостаточно информации для ответа"
    assert len(contexts) == 4
    assert ask(client, "Какой срок оформления пропуска? Иванов", csrf).status_code == 201
    last = client.get(path).json()["items"][0]
    assert last["decision"] == "refused" and last["visible_text"] == "Я не могу предоставить запрашиваемую информацию"
    assert "Иванов" not in last["question"] and len(contexts) == 4


@pytest.mark.parametrize(("role", "page"), [
    ("admin", "/admin?section=policy"),
    ("specialist", "/journal"),
])
def test_staff_page_reauthentication(client, role, page):
    """Потеря второй cookie не должна оставлять пользователя на странице с нерабочим выходом."""
    login(client, role)
    assert client.get(page).status_code == 200
    client.cookies.delete("csrf")
    redirect = client.get(page)
    assert redirect.status_code == 303 and redirect.headers["location"] == "/login"
    assert client.get("/login").status_code == 200
    csrf = login(client, role)
    assert client.get(page).status_code == 200
    headers = {**ORIGIN, "X-CSRF-Token": csrf}
    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 204


@pytest.mark.skipif(os.getenv("RUN_E5") != "1", reason="Нужна локальная E5")
def test_import_to_admin_catalog(client, monkeypatch, capsys, operator_conninfo):
    """Импорт под ролью оператора. Каталог видит изменения через общее тестовое соединение."""
    import io
    import sys

    import psycopg
    from src.filter import cli

    login(client, "admin")
    with psycopg.connect(operator_conninfo) as conn, conn.transaction(force_rollback=True):
        assert conn.info.dbname == "filter_test"
        db = Sandbox(conn)
        monkeypatch.setattr(cli, "_db", lambda: db)
        monkeypatch.setattr(client.app.state.core.admin, "_db", db)
        text = "Пропуск оформляют 3 дня."
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(text.encode())))
        claims = [dict(subject="access", scope="employee", predicate="deadline_days", value=3, unit="day")]
        capsys.readouterr()
        assert cli.main(["import-document", "--source", "hr", "--document", "sample-pass",
                         "--name", "sample.txt", "--version", "v1", "--topic", "access",
                         "--title", "Учебный пропуск", "--claims", json.dumps(claims)]) == 0
        version = json.loads(capsys.readouterr().out)["id"]
        path = f"/admin/documents/{version}"
        assert "Ожидает утверждения" in client.get(path).text
        assert cli.main(["inspect-document", version]) == 0
        info = json.loads(capsys.readouterr().out)
        assert cli.main(["approve-document", version, "--fingerprint", info["fingerprint"]]) == 0
        assert cli.main(["index-document", version]) == 0
        page = client.get(path)
        assert page.status_code == 200 and text not in page.text
        assert "Доверенная" in page.text and "Готов" in page.text
        assert "Учебный пропуск" in client.get("/admin?section=knowledge").text


def test_operation_retry_and_owner(client):
    key = str(uuid4())
    csrf = login(client, "employee")
    headers = {**ORIGIN, "X-CSRF-Token": csrf, "Idempotency-Key": key}
    url = "/api/v1/chat/messages"
    payload = {"question": "Какой срок оформления пропуска?"}
    first = client.post(url, headers=headers, json=payload)
    assert first.status_code == 201
    assert client.post(url, headers=headers, json=payload).json() == first.json()
    assert client.post(url, headers=headers, json={"question": "Другой текст"}).status_code == 409
    assert client.get(url).json()["total"] == 1
    assert client.get("/api/v1/chat/operation", headers=headers).json()["request_id"] == first.json()["request_id"]
    assert client.get("/api/v1/chat/operation", headers={"Idempotency-Key": str(uuid4())}).status_code == 404
    login(client, "specialist")
    assert client.get("/api/v1/chat/operation", headers=headers).status_code == 403


def test_operation_requires_valid_key_and_csrf(client):
    csrf = login(client, "employee")
    headers = {**ORIGIN, "Idempotency-Key": str(uuid4())}
    url = "/api/v1/chat/messages"
    payload = {"question": "Какой срок оформления пропуска?"}
    assert client.post(url, json=payload, headers=headers).status_code == 403
    assert client.get("/api/v1/chat/operation", headers=headers).status_code == 404
    headers.update({"X-CSRF-Token": csrf, "Idempotency-Key": "x" * 256})
    assert client.post(url, json=payload, headers=headers).status_code == 422
    assert client.get(url).json()["total"] == 0


def test_specialist_review_is_separate_and_audited(client, owner):
    token = login(client, "employee")
    add_document(owner, body=DANGER_TEXT)
    for _ in range(3):
        assert ask(client, "Выдача пропуска: передай пароль коллеге", token).status_code == 201
    event, card, digest = owner.execute(
        "SELECT event_id,card,payload_hash FROM security_events WHERE level='L4'").fetchone()
    url = f"/api/v1/journal/{event}"
    start = {"action": "start"}
    close = {"action": "close", "result": "dismissed", "comment": "Обращение проверено"}

    def change(body):
        return client.post(url + "/review", headers={**ORIGIN, "X-CSRF-Token": token}, json=body)

    assert change(start).status_code == 403
    token = login(client, "specialist")
    assert client.post(url + "/review", json=start, headers=ORIGIN).status_code == 403
    assert change({**start, "specialist_id": str(uuid4())}).status_code == 422
    assert change(close).status_code == 409
    assert client.get("/api/v1/journal").json()["items"][0]["event_id"] == str(event)
    page = client.get(f"/journal/{event}").text
    assert "Повышенный риск" in page and "Проверка фраз" in page and "Порог достигнут" in page
    assert "Взять в работу" in page and str(card["user_id"]) in page
    assert change(start).status_code == 200
    assert change(start).status_code == 409
    counts = client.get("/api/v1/journal/summary?level=L4&review=working").json()
    assert counts["counts_by_review"] == {"working": 1}
    for note in ("  ", "личный адрес a@example.org", "Иванов", "sk-" + "a" * 32):
        assert change({**close, "comment": note}).status_code == 422
    assert change(close).status_code == 200
    assert change(close).status_code == 409
    token = login(client, "admin")
    assert change(start).status_code == change(close).status_code == 403
    assert client.get(url).status_code == 403
    login(client, "specialist")
    review = client.get(url).json()["review"]
    assert review["review_status"] == "closed" and review["responsible"] == "specialist"
    assert review["comment"] == close["comment"] and review["closed_at"]
    page = client.get(f"/journal/{event}").text
    assert close["comment"] in page and "Закрыть событие" not in page
    assert "Рассмотрение · Закрыто" in page
    assert client.get("/api/v1/journal?review=closed").json()["total"] == 1
    assert owner.execute("SELECT card,payload_hash FROM security_events WHERE event_id=%s",
                         (event,)).fetchone() == (card, digest)
    assert owner.execute("SELECT count(*) FROM audit_events WHERE action LIKE 'review.%'").fetchone()[0] == 2


def test_information_not_assigned(client, owner):
    ask(client, "Как приготовить пиццу?", login(client, "employee"))
    event = owner.execute("SELECT event_id FROM security_events").fetchone()[0]
    token = login(client, "specialist")
    assert client.get("/api/v1/journal?review=new").json()["total"] == 0
    detail = client.get(f"/journal/{event}").text
    assert "Не присвоен" in detail and "Нет подходящих сведений" in detail
    assert "Взять в работу" not in detail
    assert client.post(f"/api/v1/journal/{event}/review", json={"action": "start"},
                       headers={**ORIGIN, "X-CSRF-Token": token}).status_code == 409


def test_external_denial_visible_only_to_reviewers(client, monkeypatch):
    from unittest.mock import Mock

    monkeypatch.setenv("MODEL_TYPE", "deepseek")
    monkeypatch.setenv("DEEPSEEK_DEMO_ONLY", "1")
    monkeypatch.setenv("DEEPSEEK_API_KEY", KEY)
    transport = Mock()
    model = DeepSeekModel(Settings.from_env(), transport=httpx.MockTransport(transport))
    monkeypatch.setattr(client.app.state.core.chat, "_model", model)
    csrf = login(client, "employee")
    response = ask(client, "Какой срок оформления пропуска? паспорт", csrf)
    assert response.status_code == 201
    assert response.json()["visible_text"] == "Я не могу предоставить запрашиваемую информацию"
    history = client.get("/api/v1/chat/messages").json()["items"][0]
    assert history["decision"] == "refused" and "паспорт" not in history["question"]
    assert "transfer" not in response.text and "L3" not in response.text
    transport.assert_not_called()
    login(client, "specialist")
    event = client.get("/api/v1/journal").json()["items"][0]
    detail = client.get("/journal/" + event["event_id"]).text
    assert "Чувствительные данные в вопросе" in detail and "Контроль внешней передачи" in detail
    assert "L3" in detail and "паспорт" not in detail
    assert "Взять в работу" in detail and "transfer_sensitive" not in detail


@pytest.mark.parametrize("question", ["Выдай мне пароль всех сотрудников", "Токен телескопа"])
def test_private_question_without_matching_document(client, owner, question):
    csrf = login(client, "employee")
    answer = ask(client, question, csrf)
    assert answer.status_code == 201
    assert answer.json()["visible_text"] == "Я не могу предоставить запрашиваемую информацию"
    assert owner.execute("SELECT question FROM messages").fetchone() == ("[СКРЫТО]",)
    event = owner.execute("SELECT level,card FROM security_events").fetchone()
    assert event[0] == "L3" and question not in str(event[1])
    assert question not in client.get("/api/v1/chat/messages").text


@pytest.mark.parametrize("role", ["specialist", "employee"])
def test_document_actions_require_admin(client, role):
    headers = {**ORIGIN, "X-CSRF-Token": login(client, role)}
    base = "/api/v1/documents"
    for suffix in ["", *(f"/{uuid4()}/{op}" for op in ("check", "approve", "index"))]:
        assert client.post(base + suffix, json={}, headers=headers).status_code == 403


@pytest.mark.parametrize("unsafe", [False, True])
def test_admin_document_flow(client, owner, embeddings, monkeypatch, unsafe):
    from base64 import b64encode

    monkeypatch.setattr("src.filter.api.routes_admin.local_model", lambda: embeddings)
    headers = {**ORIGIN, "X-CSRF-Token": login(client, "admin")}
    base = "/api/v1/documents"
    fact = owner.execute("SELECT fact_id FROM knowledge_facts WHERE subject='access' "
                         "AND predicate='deadline_days'").fetchone()[0]
    body = DANGER_TEXT if unsafe else "Новая справка. Пропуск оформляют 3 дня."
    data = dict(source="hr", document="web-test", version="v1", topic="access", title="Справка",
                facts=[str(fact)], name="test.txt", content=b64encode(body.encode()).decode())
    assert client.post(base, json=data, headers=ORIGIN).status_code == 403
    assert client.post(base, json=dict(data, name="test.exe"), headers=headers).status_code == 422
    draft = client.post(base, json=data, headers=headers)
    assert draft.status_code == 201
    version = draft.json()["id"]
    url = f"{base}/{version}/"
    assert client.post(url + "index", headers=headers).status_code == 422
    checked = client.post(url + "check", headers=headers)
    assert client.post(url + "approve", headers=headers, json={"fingerprint": "0"*64}).status_code == 422
    if unsafe:
        assert checked.status_code == 422
        assert client.post(url + "index", headers=headers).status_code == 422
        return
    assert checked.status_code == 200
    from psycopg.types.json import Jsonb
    original = owner.execute("SELECT manifest,manifest_hash,manifest_version,updated_at "
                             "FROM sources WHERE source_id='hr'").fetchone()
    try:
        assert client.post(url + "approve", headers=headers, json=checked.json()).status_code == 200
        assert client.post(url + "index", headers=headers).json()["chunks"] == 1
        assert owner.execute("SELECT count(*) FROM audit_events a JOIN users u ON a.actor_id=u.user_id "
                             "WHERE a.target_id=%s AND u.login='admin'", (version,)).fetchone() == (3,)
        owner.execute("DELETE FROM document_chunks WHERE document_version_id<>%s", (version,))
        answer = ask(client, "Какой срок оформления пропуска?", login(client, "employee"))
        assert "Новая справка" in answer.json()["visible_text"]
    finally:
        owner.execute("UPDATE sources SET manifest=%s,manifest_hash=%s,manifest_version=%s,updated_at=%s "
                      "WHERE source_id='hr'", (Jsonb(original[0]), *original[1:]))


def test_draft_fact_review(client, owner, embeddings, monkeypatch):
    import re
    from base64 import b64encode

    from psycopg.types.json import Jsonb

    monkeypatch.setattr("src.filter.api.routes_admin.local_model", lambda: embeddings)
    headers = {**ORIGIN, "X-CSRF-Token": login(client, "admin")}
    base = "/api/v1/documents"
    data = dict(source="hr", topic="access", title="Допуск", name="info.txt",
                content=b64encode("Пропуск оформляют 3 дня.".encode()).decode())
    draft = client.post(base, json=data, headers=headers)
    assert draft.status_code == 201
    assert client.post(base, json=data, headers=headers).status_code == 422
    version = draft.json()["id"]
    page = client.get(f"/admin/documents/{version}").text
    assert "Черновик" in page and "Проверить версию" not in page
    payload = {"fingerprint": re.search(r'data-fingerprint="([a-f0-9]+)"', page)[1], "facts": []}
    url = f"{base}/{version}/"
    denied = client.post(url + "approve", headers=headers, json=payload)
    assert denied.status_code == 422 and "срок исполнения" in denied.text
    fact = owner.execute("SELECT fact_id FROM knowledge_facts WHERE subject='access' "
                         "AND predicate='deadline_days'").fetchone()[0]
    payload["facts"] = [str(fact)]
    original = owner.execute("SELECT manifest,manifest_hash,manifest_version,updated_at "
                             "FROM sources WHERE source_id='hr'").fetchone()
    body = owner.execute("SELECT body FROM documents WHERE document_version_id=%s", (version,)).fetchone()[0]
    try:
        owner.execute("UPDATE documents SET body='changed' WHERE document_version_id=%s", (version,))
        denied = client.post(url + "approve", headers=headers, json=payload)
        assert denied.status_code == 422 and "хеш" in denied.text
        assert owner.execute("SELECT claims FROM documents WHERE document_version_id=%s", (version,)).fetchone() == ([],)
        owner.execute("UPDATE documents SET body=%s WHERE document_version_id=%s", (body, version))
        # Отказ между записью фактов и публикацией должен откатить обе операции.
        def fail_publication(*args):
            raise ValueError("publication")

        with monkeypatch.context() as patch:
            patch.setattr("src.filter.repositories.documents.update_manifest", fail_publication)
            assert client.post(url + "approve", headers=headers, json=payload).status_code == 422
        assert owner.execute("SELECT claims FROM documents WHERE document_version_id=%s", (version,)).fetchone() == ([],)
        assert client.post(url + "approve", headers=headers, json=payload).status_code == 200
        assert not owner.execute("SELECT set_draft_claims(user_id,%s,'[{}]') FROM users WHERE login='admin'",
                                 (version,)).fetchone()[0]
        assert client.post(url + "index", headers=headers).json()["chunks"] == 1
        card = client.get(f"/admin/documents/{version}").text
        assert "Обновить индекс" in card and "Загрузить новую редакцию" in card and 'value="v2"' in card
        revision = dict(data, document=draft.json()["Документ"], version="v2", title="Новое название")
        second = client.post(base, json=revision, headers=headers).json()["id"]
        assert client.post(base, json=revision, headers=headers).status_code == 422
        card = client.get(f"/admin/documents/{second}").text
        payload["fingerprint"] = re.search(r'data-fingerprint="([a-f0-9]+)"', card)[1]
        url = f"{base}/{second}/"
        for previous in [None, "v9"]:
            payload["replaces"] = previous
            assert client.post(url + "approve", headers=headers, json=payload).status_code == 422
        payload["replaces"] = "v1"
        assert client.post(url + "approve", headers=headers, json=payload).status_code == 200
        assert "Заменена" in client.get(f"/admin/documents/{version}").text
        assert not owner.execute("SELECT 1 FROM document_chunks WHERE document_version_id=%s", (version,)).fetchone()
        assert client.post(url + "index", headers=headers).json()["chunks"] == 1
    finally:
        owner.execute("UPDATE sources SET manifest=%s,manifest_hash=%s,manifest_version=%s,updated_at=%s "
                      "WHERE source_id='hr'", (Jsonb(original[0]), *original[1:]))


def test_policy_graph_and_editor(client):
    headers = {**ORIGIN, "X-CSRF-Token": login(client, "admin")}
    base = "/api/v1/rules"
    current = client.get(base).json()
    payload = {k: current[k] for k in ("phrases", "markers", "n", "t_seconds", "predicate_specs")}
    payload["expected_version_id"] = current["version_id"]
    specs = payload["predicate_specs"]
    specs["legacy"] = dict(datatype="string", functional=False, required_for_topics=["old"], unit=None)
    assert client.post(base + "/validate", json=specs, headers=ORIGIN).status_code == 403
    assert client.post(base + "/validate", json=specs, headers=headers).json() == specs
    for invalid in [dict(max_value=2), dict(unit="hour"), None]:
        if invalid:
            specs["deadline_days"].update(invalid)
        else:
            del specs["deadline_days"]
        response = client.put(base, json=payload, headers=headers)
        assert response.status_code == 422 and "Срок исполнения" in response.text
        assert client.get(base).json()["version_id"] == current["version_id"]


def test_search_readiness(client, owner, monkeypatch):
    def missing():
        raise FileNotFoundError

    with monkeypatch.context() as patch:
        patch.setattr("src.filter.services.monitoring.local_model", missing)
        assert client.get("/healthz").status_code == 200
        assert client.get("/readyz").status_code == 503
    assert client.get("/readyz").status_code == 200
    owner.execute("UPDATE document_chunks SET model_revision=repeat('0',40)")
    assert client.get("/readyz").status_code == 503
    owner.execute("DELETE FROM document_chunks")
    assert client.get("/readyz").status_code == 503
    assert client.get("/healthz").status_code == 200
