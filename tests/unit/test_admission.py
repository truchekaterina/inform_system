"""Допуск контекста: порядок проверок, единый снимок, решение."""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from unittest.mock import Mock
from uuid import uuid4

import pytest
from src.common.errors import DomainDenial, Unavailable
from src.filter.domain.admission import AdmissionDecision, TurnSnapshot, admit
from src.filter.services.chat import ChatService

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


def indexed_snapshot(snapshot):
    from uuid import uuid5

    from src.filter.domain.chunking import Candidate

    item = snapshot.chunks[0]
    version = uuid4()
    hit = Candidate(uuid5(version, f"0:0:{item.digest}"), version, 0, 0, len(item.text),
                    item.text, item.digest, 1.0)
    return replace(snapshot, chunks=(replace(item, topic_id=snapshot.topic_id,
                       document_version_id=version, fragments=(hit,)),))


@pytest.mark.parametrize("changes", [{"graph_version": None}, {"facts": ()}])
def test_graph_required_even_without_claims(policy, changes, embeddings):
    snapshot = build(policy, [make_chunk(claims=())], [make_fact()], topic="other")
    repo, model = Mock(), Mock()
    repo.existing.return_value = None
    repo.load.return_value = replace(indexed_snapshot(snapshot), **changes)
    with pytest.raises(Unavailable):
        ChatService(repo, model).ask(Mock(user_id=uuid4()), uuid4(), "Вопрос")
    model.generate.assert_not_called()
    assert repo.record_refusal.call_args.args[0].reason_code == "technical_error"


def test_generation_error_log_omits_exception_text(snapshot, caplog, embeddings):
    snapshot = indexed_snapshot(snapshot)
    repo, model = Mock(), Mock()
    repo.existing.return_value = None
    repo.load.return_value = snapshot
    model.generate.side_effect = RuntimeError("private content")
    request_id = uuid4()
    with pytest.raises(Unavailable):
        ChatService(repo, model).ask(Mock(user_id=uuid4()), request_id, "Вопрос")
    assert str(request_id) in caplog.text and "RuntimeError" in caplog.text
    assert "private content" not in caplog.text
