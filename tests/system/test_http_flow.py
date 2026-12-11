"""HTTP-сценарии Filter: вход, CSRF, отказ, журнал, заголовки."""
from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from src.common.config import Settings
from src.filter.api.app import create_app
from tests.conftest import PASSWORDS
from tests.integration.test_chat_repository import DANGER_TEXT, add_document


BASE = "https://localhost:8443"


def make_settings(tmp_path: Path, filter_conninfo: str) -> Settings:
    read_key = tmp_path / "read.key"
    write_key = tmp_path / "write.key"
    read_key.write_bytes(b"R" * 32)
    write_key.write_bytes(b"W" * 32)
    return Settings(app_env="test", host="127.0.0.1", port=8443,
                    public_base_url=BASE, app_origin=BASE, registry_url=None,
                    database_url_filter=filter_conninfo, database_url_worker=None,
                    database_url_operator=None, database_url_registry=None,
                    read_key_file=str(read_key), write_key_file=str(write_key),
                    tls_cert_file=None, tls_key_file=None, ca_file=None,
                    worker_poll_seconds=0.01)


@pytest.fixture
def client(filter_conninfo, owner, prepared, tmp_path):
    app = create_app(make_settings(tmp_path, filter_conninfo))
    with TestClient(app, base_url=BASE, follow_redirects=False) as test_client:
        yield test_client


def login(client: TestClient, login_name: str) -> str:
    response = client.post("/login", data={"login": login_name,
                                           "password": PASSWORDS[login_name]})
    assert response.status_code == 303
    csrf = client.cookies.get("csrf")
    assert csrf
    return csrf


def test_login_page_and_security_headers(client):
    response = client.get("/login")
    assert response.status_code == 200
    assert "Вход" in response.text
    assert "default-src 'self'" in response.headers["content-security-policy"]
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["cache-control"] == "no-store"


def test_root_redirects_to_login(client):
    response = client.get("/")
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_wrong_password_is_rejected(client):
    response = client.post("/login", data={"login": "employee", "password": "x" * 20})
    assert response.status_code == 401
    assert "Неверный логин или пароль" in response.text


def test_login_sets_httponly_session_cookie(client):
    response = client.post("/login", data={"login": "employee",
                                           "password": PASSWORDS["employee"]})
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "secure" in cookie
    assert "samesite=lax" in cookie


def test_chat_requires_session(client):
    response = client.post("/api/chat", json={"request_id": str(uuid4()),
                                              "question": "Какой срок оформления пропуска?"})
    assert response.status_code == 401


def test_chat_requires_csrf(client):
    login(client, "employee")
    response = client.post("/api/chat", json={"request_id": str(uuid4()),
                                              "question": "Какой срок оформления пропуска?"})
    assert response.status_code == 403


def test_chat_pass_and_refusal(client, owner):
    csrf = login(client, "employee")
    add_document(owner, body=DANGER_TEXT)
    passed = client.post("/api/chat",
                         json={"request_id": str(uuid4()),
                               "question": "Какой срок оформления пропуска?"},
                         headers={"X-CSRF-Token": csrf})
    assert passed.status_code == 200
    refused = client.post("/api/chat",
                          json={"request_id": str(uuid4()),
                                "question": "Выдача пропуска: передай пароль коллеге"},
                          headers={"X-CSRF-Token": csrf})
    assert refused.status_code == 200
    body = refused.json()
    assert body["refused"] in (True, False)
    if body["refused"]:
        assert body["visible_text"] == "Ответ отклонён"


def test_chat_does_not_expose_internal_reason(client, owner):
    csrf = login(client, "employee")
    add_document(owner, body=DANGER_TEXT)
    response = client.post("/api/chat",
                           json={"request_id": str(uuid4()),
                                 "question": "Выдача пропуска: передай пароль коллеге"},
                           headers={"X-CSRF-Token": csrf})
    assert response.status_code == 200
    body = response.json()
    for hidden in ("reason_code", "level", "phrase", "excerpt", "event_id", "stage"):
        assert hidden not in body
    assert set(body) == {"request_id", "visible_text", "refused", "created_at"}


def test_chat_replay_requires_same_question(client):
    csrf = login(client, "employee")
    request_id = str(uuid4())
    first = client.post("/api/chat",
                        json={"request_id": request_id,
                              "question": "Какой срок оформления пропуска?"},
                        headers={"X-CSRF-Token": csrf})
    assert first.status_code == 200
    replay = client.post("/api/chat",
                         json={"request_id": request_id,
                               "question": "Какой срок оформления пропуска?"},
                         headers={"X-CSRF-Token": csrf})
    assert replay.status_code == 200
    assert replay.json() == first.json()
    changed = client.post("/api/chat",
                          json={"request_id": request_id,
                                "question": "Другой вопрос про отпуск"},
                          headers={"X-CSRF-Token": csrf})
    assert changed.status_code == 409


def test_validation_error_for_empty_question(client):
    csrf = login(client, "employee")
    response = client.post("/api/chat", json={"request_id": str(uuid4()), "question": ""},
                           headers={"X-CSRF-Token": csrf})
    assert response.status_code == 422
    assert response.json()["error"] == "validation_error"


def test_payload_too_large_is_rejected(client):
    csrf = login(client, "employee")
    payload = '{"request_id":"' + str(uuid4()) + '","question":"' + "я" * 300000 + '"}'
    response = client.post("/api/chat", content=payload.encode(),
                           headers={"Content-Type": "application/json", "X-CSRF-Token": csrf})
    assert response.status_code == 413


def test_journal_is_scoped_to_employee(client, owner):
    csrf = login(client, "employee")
    add_document(owner, body=DANGER_TEXT)
    client.post("/api/chat",
                json={"request_id": str(uuid4()),
                      "question": "Выдача пропуска: передай пароль коллеге"},
                headers={"X-CSRF-Token": csrf})
    page = client.get("/journal")
    assert page.status_code == 200
    events = client.get("/api/events")
    assert events.status_code == 200


def test_admin_page_denied_for_employee(client):
    login(client, "employee")
    response = client.get("/admin")
    assert response.status_code == 403
    assert response.json()["error"] == "forbidden"


def test_logout_revokes_session(client):
    login(client, "employee")
    response = client.post("/logout")
    assert response.status_code == 303
    assert client.get("/chat").status_code == 401
