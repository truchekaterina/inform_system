"""Проверка происхождения: hash, manifest, активность, сроки, дубликаты, размеры."""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from uuid import uuid4

import pytest
from src.common.canonical import canonical_hash
from src.filter.domain.limits import MAX_CONTEXT_DOCUMENTS, MAX_DOCUMENT_BYTES
from src.filter.domain.manifest import (
    ManifestEntry,
    ProvenanceError,
    SourceManifest,
    context_digest,
    verified_context,
)
from src.filter.repositories.snapshot import SnapshotError, parse_manifest

from tests.unit.conftest import LATER, NOW, TEXT, make_chunk, make_manifest


def check(chunks, manifests, now=NOW):
    return verified_context(chunks, manifests, now)


def manifest_for(chunks) -> dict[str, SourceManifest]:
    entries = {}
    for chunk in chunks:
        entry = ManifestEntry(document_id=chunk.key.document, version_id=chunk.key.version,
                              content_sha256=chunk.digest, claims=chunk.claims,
                              state="active", valid_from=NOW - timedelta(days=1),
                              valid_to=LATER, scope="employee")
        entries[(entry.document_id, entry.version_id)] = entry
    return {"hr": SourceManifest(source_id="hr", active=True, manifest_version=str(uuid4()),
                                 manifest_hash="0" * 64, entries=entries)}


def test_happy_path_returns_utf8_context(chunk):
    data = check([chunk], {chunk.key.source: make_manifest(chunk)})
    assert data == TEXT.encode("utf-8")
    assert context_digest(data) == context_digest(data)


def test_duplicates_collapse(chunk):
    manifest = make_manifest(chunk)
    assert check([chunk, chunk], {chunk.key.source: manifest}) == TEXT.encode("utf-8")


def test_empty_context(chunk):
    with pytest.raises(ProvenanceError) as info:
        check([], {})
    assert info.value.reason == "no_context"


def test_too_many_chunks(chunk):
    chunks = [make_chunk(document=f"d{index}") for index in range(MAX_CONTEXT_DOCUMENTS + 1)]
    with pytest.raises(ProvenanceError) as info:
        check(chunks, {chunk.key.source: make_manifest(chunk)})
    assert info.value.reason == "technical_error"


def test_unknown_source(chunk):
    with pytest.raises(ProvenanceError) as info:
        check([chunk], {})
    assert info.value.reason == "source_unknown"


def test_disabled_source(chunk):
    with pytest.raises(ProvenanceError) as info:
        check([chunk], {chunk.key.source: make_manifest(chunk, active=False)})
    assert info.value.reason == "source_disabled"


def test_unknown_version(chunk):
    manifest = make_manifest(chunk)
    other = replace(chunk, key=replace(chunk.key, version="v9"))
    with pytest.raises(ProvenanceError) as info:
        check([other], {chunk.key.source: manifest})
    assert info.value.reason == "source_invalid_version"


def test_tampered_text(chunk):
    manifest = make_manifest(chunk)
    tampered = replace(chunk, text="Срок оформления пропуска — 30 дней.")
    with pytest.raises(ProvenanceError) as info:
        check([tampered], {chunk.key.source: manifest})
    assert info.value.reason == "source_integrity_error"


def test_manifest_hash_mismatch(chunk):
    manifest = make_manifest(chunk, content_sha256="0" * 64)
    with pytest.raises(ProvenanceError) as info:
        check([chunk], {chunk.key.source: manifest})
    assert info.value.reason == "source_integrity_error"


def test_claims_mismatch(chunk):
    manifest = make_manifest(chunk)
    other = replace(chunk, claims=())
    with pytest.raises(ProvenanceError) as info:
        check([other], {chunk.key.source: manifest})
    assert info.value.reason == "source_integrity_error"


def test_document_without_claims_is_allowed(chunk):
    """Отсутствие структурированных утверждений не является нарушением целостности.

    Обязательность утверждений проверяется политикой и графом, а не пустым списком.
    """
    empty = replace(chunk, claims=())
    manifest = make_manifest(empty)
    assert check([empty], {chunk.key.source: manifest}) == TEXT.encode("utf-8")


@pytest.mark.parametrize("state, valid_from, valid_to", [
    ("draft", NOW - timedelta(days=1), LATER),
    ("active", NOW + timedelta(days=1), LATER),
    ("active", NOW - timedelta(days=10), NOW - timedelta(days=1)),
])
def test_version_not_current(chunk, state, valid_from, valid_to):
    manifest = make_manifest(chunk, state=state, valid_from=valid_from, valid_to=valid_to)
    with pytest.raises(ProvenanceError) as info:
        check([chunk], {chunk.key.source: manifest})
    assert info.value.reason == "source_invalid_version"


def test_empty_text_rejected(chunk):
    empty = replace(chunk, text="", digest=sha256(b"").hexdigest())
    manifest = make_manifest(empty)
    with pytest.raises(ProvenanceError):
        check([empty], {chunk.key.source: manifest})


def test_oversized_document_rejected():
    """FIX-14: отдельный документ больше 16 КиБ отклоняется."""
    big = make_chunk(text="я" * (MAX_DOCUMENT_BYTES // 2 + 1), document="big")
    assert len(big.text.encode("utf-8")) > MAX_DOCUMENT_BYTES
    with pytest.raises(ProvenanceError) as info:
        check([big], {big.key.source: make_manifest(big)})
    assert info.value.reason == "technical_error"
    assert info.value.evidence == ("document_size",)


def test_duplicate_version_does_not_inflate_context_size():
    """FIX-13: повтор версии учитывается один раз, размер контекста не удваивается."""
    text = "я" * (MAX_DOCUMENT_BYTES // 2)
    chunks = [make_chunk(text=text, claims=(), document=f"d{index}") for index in range(3)]
    data = check([chunks[0], chunks[0], chunks[1]], manifest_for(chunks))
    assert data.count(text.encode("utf-8")) == 2


def _entry(**overrides):
    data = {"document_id": "doc", "version_id": "v1", "content_sha256": "0" * 64,
            "claims": [], "state": "active", "valid_from": "2025-01-01T00:00:00Z",
            "valid_to": None, "scope": "employee"}
    data.update(overrides)
    return data


def test_manifest_duplicate_entries_rejected():
    """FIX-15: противоречивые записи manifest отклоняются, а не перезаписываются."""
    payload = {"documents": [_entry(), _entry()]}
    with pytest.raises(SnapshotError):
        parse_manifest("hr", payload, uuid4(), canonical_hash(payload), True)


@pytest.mark.parametrize("broken", [
    _entry(state="unknown"),
    _entry(state="archived"),
    _entry(content_sha256="not-a-hash"),
    _entry(valid_from="2025-02-01T00:00:00Z", valid_to="2025-01-01T00:00:00Z"),
    _entry(document_id=""),
])
def test_manifest_entry_validation(broken):
    with pytest.raises(SnapshotError):
        payload = {"documents": [broken]}
        parse_manifest("hr", payload, uuid4(), canonical_hash(payload), True)


def test_manifest_overlapping_active_versions_rejected():
    payload = {"documents": [_entry(version_id="v1"),
                             _entry(version_id="v2", valid_from="2025-06-01T00:00:00Z")]}
    with pytest.raises(SnapshotError):
        parse_manifest("hr", payload, uuid4(), canonical_hash(payload), True)


@pytest.mark.parametrize("field", ["subject", "scope", "predicate", "unit"])
def test_claim_rejects_non_string_fields(field):
    claim = dict(subject="access", scope="employee", predicate="deadline_days", value=3, unit="day")
    claim[field] = 42
    payload = {"documents": [_entry(claims=[claim])]}
    with pytest.raises(SnapshotError, match="manifest_invalid"):
        parse_manifest("hr", payload, uuid4(), canonical_hash(payload), True)
