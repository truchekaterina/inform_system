"""Клиент доставки: ack, идемпотентность, классификация ошибок."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import httpx
import pytest
from src.common.canonical import payload_hash
from src.common.config import ConfigError
from src.common.delivery import DeliveryError, RegistryClient, envelope_for
from src.filter.domain.card import build_card, build_envelope

KEY = b"k" * 32


def make_envelope(attempt_no: int = 1) -> dict:
    card = build_card(event_id=uuid4(), request_id=uuid4(), user_id=uuid4(), topic_id="access",
                      policy_version_id=uuid4(),
                      created_at=datetime(2026, 1, 1, 12, tzinfo=UTC),
                      reason_code="danger_phrase", question="вопрос",
                      phrase="передай пароль", excerpt="фрагмент")
    return envelope_for(card, attempt_no)


def client(handler) -> RegistryClient:
    return RegistryClient("https://registry:8092", KEY,
                          transport=httpx.MockTransport(handler))


def test_default_attempt_deadline_matches_spec():
    """ТЗ §11: тайм-аут попытки — 2 с общим дедлайном, а не только на connect."""
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={}))
    registry = RegistryClient("https://registry:8092", KEY, transport=transport)
    try:
        assert registry._client.timeout == httpx.Timeout(2.0)
    finally:
        registry.close()


def ack_for(envelope: dict, accepted: int | None = None) -> dict:
    return {"schema_version": 2, "event_id": envelope["card"]["event_id"],
            "accepted_at": "2026-01-01T12:00:00Z",
            "attempt_no": envelope["attempt_no"],
            "accepted_attempt": accepted if accepted is not None else envelope["attempt_no"],
            "payload_hash": envelope["payload_hash"]}


def test_non_ascii_service_key_is_rejected():
    with pytest.raises(ConfigError):
        RegistryClient("https://registry:8092", b"\xb4" * 32)


def test_successful_delivery_verifies_ack():
    envelope = make_envelope()
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["key"] = request.headers.get("X-Service-Key")
        return httpx.Response(201, json=ack_for(envelope))

    with client(handler) as registry:
        ack = registry.send_card(envelope)
    assert seen["key"] == KEY.decode()
    assert ack.payload_hash == envelope["payload_hash"]
    assert ack.accepted_attempt == 1


def test_replay_returns_200_and_is_accepted():
    envelope = make_envelope(2)

    reply = ack_for(envelope, accepted=1)

    with client(lambda request: httpx.Response(200, json=reply)) as registry:
        ack = registry.send_card(envelope)
    assert ack.accepted_attempt == 1
    assert ack.payload_hash == envelope["payload_hash"]


@pytest.mark.parametrize("field", ["attempt_no", "accepted_attempt"])
def test_ack_with_invalid_attempt_number(field):
    envelope = make_envelope()
    payload = ack_for(envelope)
    payload[field] = 2
    with client(lambda request: httpx.Response(201, json=payload)) as registry:
        with pytest.raises(DeliveryError) as info:
            registry.send_card(envelope)
    assert info.value.outcome == "invalid_ack"


@pytest.mark.parametrize("status", [409, 400, 401, 403, 404, 422])
def test_permanent_errors(status):
    envelope = make_envelope()
    with client(lambda request: httpx.Response(status, json={"error": "x"})) as registry:
        with pytest.raises(DeliveryError) as info:
            registry.send_card(envelope)
    assert info.value.permanent is True
    assert info.value.status == status


@pytest.mark.parametrize("status", [429, 500, 503])
def test_temporary_errors(status):
    envelope = make_envelope()
    with client(lambda request: httpx.Response(status, json={})) as registry:
        with pytest.raises(DeliveryError) as info:
            registry.send_card(envelope)
    assert info.value.permanent is False


def test_transport_error_is_temporary():
    def handler(request):
        raise httpx.ConnectError("нет связи", request=request)

    with client(handler) as registry:
        with pytest.raises(DeliveryError) as info:
            registry.send_card(make_envelope())
    assert info.value.permanent is False


def test_wrong_event_id_in_ack_is_invalid():
    envelope = make_envelope()
    payload = ack_for(envelope)
    payload["event_id"] = str(uuid4())
    with client(lambda request: httpx.Response(201, json=payload)) as registry:
        with pytest.raises(DeliveryError) as info:
            registry.send_card(envelope)
    assert info.value.outcome == "invalid_ack"


def test_wrong_hash_in_ack_is_invalid():
    envelope = make_envelope()
    payload = ack_for(envelope)
    payload["payload_hash"] = "0" * 64
    with client(lambda request: httpx.Response(201, json=payload)) as registry:
        with pytest.raises(DeliveryError):
            registry.send_card(envelope)


def test_non_json_ack_is_invalid():
    with client(lambda request: httpx.Response(201, text="ok")) as registry:
        with pytest.raises(DeliveryError):
            registry.send_card(make_envelope())


def test_envelope_for_recomputes_hash():
    envelope = make_envelope()
    assert envelope["payload_hash"] == payload_hash(envelope["card"])
    assert build_envelope(envelope["card"], 2)["payload_hash"] == envelope["payload_hash"]


def test_client_requires_key():
    with pytest.raises(ValueError):
        RegistryClient("https://registry:8092", b"")


def test_total_deadline_cancels_transport():
    cancelled = []

    async def delayed(request):
        try:
            await asyncio.sleep(1)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise
        return httpx.Response(200)

    with RegistryClient("https://registry", KEY, timeout=0.02,
                        transport=httpx.MockTransport(delayed)) as registry:
        with pytest.raises(DeliveryError, match="TimeoutError") as error:
            registry.send_card(make_envelope())
    assert cancelled and not error.value.permanent
