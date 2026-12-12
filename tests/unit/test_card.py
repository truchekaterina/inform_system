"""Карточка отказа DTO v2 и её конверт."""
from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError
from src.common.canonical import payload_hash
from src.common.contracts import Card, CardEnvelope
from src.filter.domain.card import build_card, build_envelope, build_prior_event


def make_card(**overrides):
    data = dict(event_id=uuid4(), request_id=uuid4(), user_id=uuid4(), topic_id="access",
                policy_version_id=uuid4(), created_at=datetime(2026, 1, 1, 12, tzinfo=UTC),
                reason_code="danger_phrase", question="Как передать пароль?",
                phrase="передай пароль", excerpt="нужно передай пароль")
    data.update(overrides)
    return build_card(**data)


def test_card_shape():
    card = make_card()
    assert card["stage"] == "phrase"
    assert card["level"] == "L3"
    assert card["created_at"].endswith("Z")
    assert card["prior_events"] == []
    assert card["prior_truncated"] is False


def test_danger_phrase_requires_phrase_and_excerpt():
    with pytest.raises(ValueError):
        make_card(phrase=None)
    with pytest.raises(ValueError):
        make_card(excerpt=None)


def test_other_reason_forbids_phrase():
    with pytest.raises(ValueError):
        make_card(reason_code="no_context", phrase="x", excerpt="y")
    card = make_card(reason_code="no_context", phrase=None, excerpt=None)
    assert card["level"] is None


def test_topic_burst_has_level_l4():
    card = make_card(reason_code="topic_burst")
    assert card["level"] == "L4"


def test_fields_are_truncated_to_limits():
    card = make_card(question="в" * 5000, phrase="п" * 300, excerpt="ф" * 600)
    assert len(card["question"]) == 4096
    assert len(card["phrase"]) == 256
    assert len(card["excerpt"]) == 512


def test_envelope_hash_matches_payload_hash():
    card = make_card()
    envelope = build_envelope(card, 1)
    assert envelope["schema_version"] == 2
    assert envelope["payload_hash"] == payload_hash(envelope["card"])
    assert CardEnvelope.model_validate(envelope).attempt_no == 1


def test_envelope_attempt_bounds():
    card = make_card()
    with pytest.raises(ValueError):
        build_envelope(card, 0)
    assert build_envelope(card, 3)["attempt_no"] == 3


def test_prior_event_builder():
    item = build_prior_event(uuid4(), "2026-01-01T11:00:00Z", "фраза", "фрагмент")
    assert item["phrase"] == "фраза"
    assert item["occurred_at"] == "2026-01-01T11:00:00Z"


def test_contract_rejects_level_mismatch():
    card = make_card()
    broken = dict(card, level="L4")
    with pytest.raises(ValidationError):
        Card.model_validate(broken)


def test_contract_rejects_extra_fields():
    card = make_card()
    with pytest.raises(ValidationError):
        Card.model_validate(dict(card, extra="x"))


def test_contract_rejects_history_outside_l4():
    card = make_card()
    prior = [build_prior_event(uuid4(), "2026-01-01T11:00:00Z", "a", "b")]
    with pytest.raises(ValidationError):
        Card.model_validate(dict(card, prior_events=prior))


def test_contract_accepts_l4_history():
    card = make_card(reason_code="topic_burst")
    prior = [build_prior_event(uuid4(), "2026-01-01T11:00:00Z", "a", "b")]
    validated = Card.model_validate(dict(card, prior_events=prior))
    assert isinstance(validated.event_id, UUID)
    assert validated.level == "L4"


def test_contract_requires_timezone():
    card = make_card()
    with pytest.raises(ValidationError):
        Card.model_validate(dict(card, created_at="2026-01-01T12:00:00"))


def test_envelope_requires_hex_hash():
    card = make_card()
    envelope = build_envelope(card, 1)
    with pytest.raises(ValidationError):
        CardEnvelope.model_validate(dict(envelope, payload_hash="nothex"))


@pytest.mark.parametrize("self_link", [True, False])
def test_bad_history_ids(self_link):
    card = make_card(reason_code="topic_burst")
    ref = UUID(card["event_id"]) if self_link else uuid4()
    prior = build_prior_event(ref, "2026-01-01T11:00:00Z", "a", "b")
    with pytest.raises(ValidationError, match="self_reference" if self_link else "duplicate_prior"):
        Card.model_validate(dict(card, prior_events=[prior] if self_link else [prior, prior]))


@pytest.mark.parametrize("change", [{"attempt_no": True}, {"attempt_no": "1"}, {"schema_version": 2.0}])
def test_strict_transport_numbers(change):
    with pytest.raises(ValidationError):
        CardEnvelope.model_validate(dict(build_envelope(make_card(), 1), **change))
