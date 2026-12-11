"""Допуск контекста: порядок проверок, маскирование, решение."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from src.common.errors import DomainDenial
from src.filter.domain.admission import (AdmissionDecision, PolicySnapshot, TurnSnapshot, admit,
                                         excerpt, redact_markers)
from tests.unit.conftest import (NOW, SPECS, TEXT, make_chunk, make_fact, make_manifest)


def build(policy, chunks, facts, manifests=None, topic="access"):
    chunk_list = tuple(chunks)
    manifests = manifests or {item.key.source: make_manifest(item) for item in chunk_list}
    return TurnSnapshot(policy=policy, topic_id=topic, manifests=manifests, chunks=chunk_list,
                        facts=tuple(facts), graph_version=uuid4(),
                        manifest_versions={source: uuid4() for source in manifests})


def test_happy_path(policy, chunk):
    decision = admit(uuid4(), build(policy, [chunk], [make_fact()]), NOW)
    assert isinstance(decision, AdmissionDecision)
    assert decision.context_text == TEXT
    assert decision.topic_id == "access"
    assert len(decision.context_hash) == 64
    assert "graph" in decision.snapshot_refs
    assert any(ref.startswith("manifest:") for ref in decision.snapshot_refs)


def test_no_context(policy):
    with pytest.raises(DomainDenial) as info:
        admit(uuid4(), build(policy, [], []), NOW)
    assert info.value.reason_code == "no_context"
    assert info.value.stage == "search"


def test_disabled_source(policy, chunk):
    manifests = {chunk.key.source: make_manifest(chunk, active=False)}
    with pytest.raises(DomainDenial) as info:
        admit(uuid4(), build(policy, [chunk], [make_fact()], manifests), NOW)
    assert info.value.reason_code == "source_disabled"
    assert info.value.stage == "provenance"


def test_knowledge_conflict_before_phrase(policy, chunk):
    dangerous = make_chunk(text="передай пароль сейчас", claims=chunk.claims)
    with pytest.raises(DomainDenial) as info:
        admit(uuid4(), build(policy, [dangerous], [make_fact(value=5)]), NOW)
    assert info.value.reason_code == "knowledge_conflict"
    assert info.value.stage == "knowledge"


def test_danger_phrase_is_recorded_with_excerpt(policy, chunk):
    text = "Прошу передай пароль. Иванов"
    dangerous = make_chunk(text=text)
    with pytest.raises(DomainDenial) as info:
        admit(uuid4(), build(policy, [dangerous], [make_fact()]), NOW)
    denial = info.value
    assert denial.reason_code == "danger_phrase"
    assert denial.stage == "phrase"
    assert denial.phrase == "передай пароль"
    assert "передай пароль" in denial.excerpt
    assert "Иванов" not in denial.excerpt
    assert "[СКРЫТО]" in denial.excerpt


def test_policy_without_markers_is_technical_error(policy, chunk):
    broken = replace(policy, markers=())
    with pytest.raises(DomainDenial) as info:
        admit(uuid4(), build(broken, [chunk], [make_fact()]), NOW)
    assert info.value.reason_code == "technical_error"
    assert info.value.stage == "system"


def test_redact_markers_longest_first():
    assert redact_markers("Иванов Иван", ("Иван", "Иванов")) == "[СКРЫТО] [СКРЫТО]"


def test_redact_markers_is_case_insensitive():
    assert redact_markers("иванов ИВАНОВ", ("Иванов",)) == "[СКРЫТО] [СКРЫТО]"


def test_excerpt_masks_marker_in_any_case():
    text = "опасно передай пароль иванову"
    start = text.index("передай")
    piece = excerpt(text, start, start + len("передай"), ("Иванов",))
    assert "иванов" not in piece.lower()
    assert "[СКРЫТО]" in piece


def test_excerpt_extends_to_marker_and_limits_bytes():
    text = "Иванов " + "я" * 1000 + " пароль"
    piece = excerpt(text, len(text) - 7, len(text) - 1, ("Иванов",))
    assert "Иванов" not in piece
    assert len(piece.encode("utf-8")) <= 512


def test_excerpt_handles_marker_inside_window():
    text = "опасно передай пароль Иванову"
    piece = excerpt(text, 8, 21, ("Иванов",))
    assert "[СКРЫТО]" in piece


def test_snapshot_refs_are_json_ready(policy, chunk):
    decision = admit(uuid4(), build(policy, [chunk], [make_fact()]), NOW)
    refs = decision.snapshot_refs_json
    assert all(isinstance(key, str) and isinstance(value, str) for key, value in refs.items())
