"""Реестр: приём DTO v2, идемпотентность, ключи, выгрузка."""
from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from src.common.config import Settings
from src.filter.domain.card import build_card, build_envelope
from src.registry.app import create_app

WRITE_KEY = "W" * 32
READ_KEY = "R" * 32
BASE = "https://registry:8092"


def make_settings(tmp_path: Path, registry_conninfo: str) -> Settings:
    read_file = tmp_path / "read.key"
    write_file = tmp_path / "write.key"
    read_file.write_bytes(READ_KEY.encode())
    write_file.write_bytes(WRITE_KEY.encode())
    return Settings(app_env="test", host="127.0.0.1", port=8092,
                    app_origin=BASE, registry_url=None, database_url_filter=None,
                    database_url_worker=None, database_url_operator=None,
                    database_url_registry=registry_conninfo, read_key_file=str(read_file),
                    write_key_file=str(write_file), tls_cert_file=None, tls_key_file=None,
                    ca_file=None, worker_poll_seconds=0.01)


def envelope(prior: bool = False) -> dict:
    reason = "topic_burst" if prior else "danger_phrase"
    prior_events = ([{"prior_event_id": str(uuid4()),
                      "occurred_at": "2026-01-01T11:00:00+00:00",
                      "phrase": "передай пароль", "excerpt": "передай пароль"}
                     ] * (1 if prior else 0))
    card = build_card(event_id=uuid4(), request_id=uuid4(), user_id=uuid4(), topic_id="access",
                      policy_version_id=uuid4(),
                      created_at=datetime(2026, 1, 1, 12, tzinfo=UTC),
                      reason_code=reason, question="вопрос?",
                      phrase="передай пароль", excerpt="передай пароль",
                      prior_events=prior_events)
    return build_envelope(card, 1)


@pytest.fixture
def client(registry_conninfo, registry_owner, prepared, tmp_path):
    registry_owner.execute("TRUNCATE deliveries, cards CASCADE")
    app = create_app(make_settings(tmp_path, registry_conninfo))
    with TestClient(app, base_url=BASE) as test_client:
        yield test_client


WRITE = {"X-Service-Key": WRITE_KEY}
READ = {"X-Service-Key": READ_KEY}


def test_card_is_accepted(client):
    body = envelope()
    response = client.post("/db/v1/cards", json=body, headers=WRITE)
    assert response.status_code == 201
    ack = response.json()
    assert ack["schema_version"] == 2
    assert ack["event_id"] == body["card"]["event_id"]
    assert ack["payload_hash"] == body["payload_hash"]
    assert ack["attempt_no"] == 1
    assert ack["accepted_attempt"] == 1


def test_replay_returns_200_without_duplicate(client, registry_owner):
    """Повторяем ранее принятую доставку и проверяем отсутствие второй записи."""
    body = envelope()
    first = client.post("/db/v1/cards", json=body, headers=WRITE).json()
    replay = client.post("/db/v1/cards", json=dict(body, attempt_no=2), headers=WRITE)
    assert replay.status_code == 200
    ack = replay.json()
    assert ack["attempt_no"] == 2
    assert ack["accepted_attempt"] == first["accepted_attempt"] == 1
    assert ack["accepted_at"] == first["accepted_at"]
    total = registry_owner.execute("SELECT count(*) FROM cards").fetchone()[0]
    assert total == 1


def test_changed_payload_for_same_event_is_conflict(client):
    """Повторный номер события при другом содержимом должен вызвать конфликт."""
    body = envelope()
    assert client.post("/db/v1/cards", json=body, headers=WRITE).status_code == 201
    card = dict(body["card"])
    card["question"] = "изменённый вопрос"
    changed = build_envelope(card, 2)
    response = client.post("/db/v1/cards", json=changed, headers=WRITE)
    assert response.status_code == 409


def test_conflicting_payload_is_rejected(client):
    body = envelope()
    client.post("/db/v1/cards", json=body, headers=WRITE)
    broken = dict(body, payload_hash="0" * 64)
    response = client.post("/db/v1/cards", json=broken, headers=WRITE)
    assert response.status_code == 422


def test_wrong_service_key_is_rejected(client):
    response = client.post("/db/v1/cards", json=envelope(),
                           headers={"X-Service-Key": "X" * 32})
    assert response.status_code == 401
    assert client.get("/db/v1/cards", headers={"X-Service-Key": ""}).status_code == 401


def test_read_key_cannot_write(client):
    """Попытка зарегистрировать карточку с правами чтения должна быть отклонена."""
    response = client.post("/db/v1/cards", json=envelope(), headers=READ)
    assert response.status_code == 401


def test_card_is_readable_and_exported(client):
    body = envelope()
    client.post("/db/v1/cards", json=body, headers=WRITE)
    event_id = body["card"]["event_id"]
    detail = client.get(f"/db/v1/cards/{event_id}", headers=READ)
    assert detail.status_code == 200
    assert detail.json()["card"]["reason_code"] == "danger_phrase"
    listing = client.get("/db/v1/cards", headers=READ)
    assert listing.status_code == 200
    assert listing.json()["items"]
    exported = client.get("/db/v1/cards.csv", headers=READ)
    assert exported.status_code == 200
    assert "event_id;request_id" in exported.text


def test_level_mismatch_is_rejected_by_contract(client):
    body = envelope()
    body["card"]["level"] = "L4"
    response = client.post("/db/v1/cards", json=body, headers=WRITE)
    assert response.status_code == 422


def test_health_endpoints(client):
    assert client.get("/healthz").json()["status"] == "ok"
    assert client.get("/readyz").status_code == 200
    assert client.get("/db/v1/health").status_code == 200


def test_codes_and_levels_are_exposed(client):
    codes = client.get("/db/v1/codes", headers=READ)
    assert codes.status_code == 200
    assert "knowledge_conflict" in codes.json()["items"]
    assert client.get("/db/v1/levels", headers=READ).json()["items"] == ["L3", "L4"]


def test_validation_error_has_unified_format(client):
    response = client.post("/db/v1/cards", json={"schema_version": 2}, headers=WRITE)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert set(response.json()["error"]) == {"code", "message", "trace_id"}
