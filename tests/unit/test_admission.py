"""Допуск контекста: порядок проверок, единый снимок, решение."""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from src.common.errors import DomainDenial
from src.filter.domain.admission import AdmissionDecision, TurnSnapshot, admit

from tests.unit.conftest import NOW, TEXT, make_chunk, make_fact, make_manifest


def build(policy, chunks, facts, manifests=None, topic="access"):
    chunk_list = tuple(chunks)
    manifests = manifests or {item.key.source: make_manifest(item) for item in chunk_list}
    return TurnSnapshot(policy=policy, topic_id=topic, manifests=manifests, chunks=chunk_list,
                        facts=tuple(facts), graph_version=uuid4(), request_time=NOW,
                        manifest_versions={source: uuid4() for source in manifests})


def test_happy_path(policy, chunk):
    decision = admit(uuid4(), build(policy, [chunk], [make_fact()]))
    assert isinstance(decision, AdmissionDecision)
    assert decision.context_text == TEXT
    assert decision.topic_id == "access"
    assert len(decision.context_hash) == 64
    assert "graph" in decision.snapshot_refs
    assert any(ref.startswith("manifest:") for ref in decision.snapshot_refs)


def test_no_context(policy):
    with pytest.raises(DomainDenial) as info:
        admit(uuid4(), build(policy, [], []))
    assert info.value.reason_code == "no_context"
    assert info.value.stage == "search"


def test_disabled_source(policy, chunk):
    manifests = {chunk.key.source: make_manifest(chunk, active=False)}
    with pytest.raises(DomainDenial) as info:
        admit(uuid4(), build(policy, [chunk], [make_fact()], manifests))
    assert info.value.reason_code == "source_disabled"
    assert info.value.stage == "provenance"


def test_knowledge_conflict_before_phrase(policy, chunk):
    dangerous = make_chunk(text="передай пароль сейчас", claims=chunk.claims)
    with pytest.raises(DomainDenial) as info:
        admit(uuid4(), build(policy, [dangerous], [make_fact(value=5)]))
    assert info.value.reason_code == "knowledge_conflict"
    assert info.value.stage == "knowledge"


def test_missing_required_claim_is_unverifiable(policy, chunk):
    """FIX-03: документ темы без обязательного утверждения не допускается."""
    no_claims = replace(chunk, claims=())
    with pytest.raises(DomainDenial) as info:
        admit(uuid4(), build(policy, [no_claims], [make_fact()],
                             {chunk.key.source: make_manifest(no_claims)}))
    assert info.value.reason_code == "knowledge_unverifiable"
    assert info.value.stage == "knowledge"


def test_danger_phrase_is_recorded_with_excerpt(policy, chunk):
    text = "Прошу передай пароль. Иванов"
    dangerous = make_chunk(text=text)
    with pytest.raises(DomainDenial) as info:
        admit(uuid4(), build(policy, [dangerous], [make_fact()]))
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
        admit(uuid4(), build(broken, [chunk], [make_fact()]))
    assert info.value.reason_code == "technical_error"
    assert info.value.stage == "system"


def test_request_time_controls_current_versions(policy, chunk):
    """FIX-12: срок действия версии проверяется на время снимка, а не на `now` вызова."""
    manifest = make_manifest(chunk, valid_to=NOW)
    snapshot = build(policy, [chunk], [make_fact()], {chunk.key.source: manifest})
    decision = admit(uuid4(), replace(snapshot, request_time=NOW - timedelta(seconds=1)))
    assert decision.topic_id == "access"
    with pytest.raises(DomainDenial) as info:
        admit(uuid4(), replace(snapshot, request_time=NOW))
    assert info.value.reason_code == "source_invalid_version"


def test_snapshot_refs_are_json_ready(policy, chunk):
    decision = admit(uuid4(), build(policy, [chunk], [make_fact()]))
    refs = decision.snapshot_refs_json
    assert all(isinstance(key, str) and isinstance(value, str) for key, value in refs.items())
