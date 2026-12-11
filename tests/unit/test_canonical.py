"""Канонический JSON и payload_hash DTO v2."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from src.common.canonical import (CanonicalError, canonical_hash, canonical_json, parse_utc,
                                  payload_hash, sha256_hex, utc_iso)


def test_canonical_json_is_order_independent():
    left = canonical_json({"b": 1, "a": [1, 2], "c": "Привет"})
    right = canonical_json({"a": [1, 2], "c": "Привет", "b": 1})
    assert left == right
    assert b"\\u" not in left  # кириллица не экранируется


def test_canonical_json_rejects_nan():
    with pytest.raises(CanonicalError):
        canonical_json({"value": float("nan")})


def test_utc_iso_requires_timezone():
    with pytest.raises(CanonicalError):
        utc_iso(datetime(2026, 1, 1, 10, 0))


def test_utc_iso_and_parse_roundtrip():
    value = datetime(2026, 1, 1, 10, 0, 0, 123456, tzinfo=timezone(timedelta(hours=3)))
    text = utc_iso(value)
    assert text.endswith("Z")
    assert parse_utc(text) == value


def test_sha256_hex_matches_vector():
    assert sha256_hex(b"abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def _card():
    return {
        "event_id": str(uuid4()),
        "request_id": str(uuid4()),
        "user_id": str(uuid4()),
        "topic_id": "access",
        "policy_version_id": str(uuid4()),
        "created_at": "2026-01-01T12:00:00+00:00",
        "stage": "phrase",
        "reason_code": "danger_phrase",
        "level": "L3",
        "question": "Как передать пароль?",
        "phrase": "передай пароль",
        "excerpt": "нужно передай пароль коллеге",
        "evidence_refs": ["phrase:abc"],
        "prior_events": [],
        "prior_truncated": False,
    }


def test_payload_hash_ignores_datetime_format():
    card = _card()
    spaced = dict(card, created_at="2026-01-01T12:00:00Z")
    assert payload_hash(card) == payload_hash(spaced)


def test_payload_hash_ignores_prior_event_order():
    first = {"prior_event_id": str(uuid4()), "occurred_at": "2026-01-01T11:00:00Z",
             "phrase": "a", "excerpt": "a"}
    second = {"prior_event_id": str(uuid4()), "occurred_at": "2026-01-01T11:30:00Z",
              "phrase": "b", "excerpt": "b"}
    base = _card()
    assert payload_hash(dict(base, prior_events=[first, second])) == payload_hash(
        dict(base, prior_events=[second, first]))


def test_payload_hash_changes_with_content():
    card = _card()
    changed = dict(card, excerpt="другой фрагмент")
    assert payload_hash(card) != payload_hash(changed)


def test_payload_hash_normalises_uuid_case():
    card = _card()
    upper = dict(card, event_id=card["event_id"].upper())
    assert payload_hash(card) == payload_hash(upper)
