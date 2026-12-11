"""Проверка происхождения: hash, manifest, активность, сроки, дубликаты."""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from src.filter.domain.manifest import (MAX_CHUNKS, ProvenanceError, context_digest,
                                        verified_context)
from tests.unit.conftest import LATER, NOW, TEXT, make_chunk, make_manifest


def check(chunks, manifests, now=NOW):
    return verified_context(chunks, manifests, now)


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
    chunks = [make_chunk(document=f"d{index}") for index in range(MAX_CHUNKS + 1)]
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


def test_empty_claims_rejected(chunk):
    empty = replace(chunk, claims=())
    with pytest.raises(ProvenanceError):
        check([empty], {chunk.key.source: make_manifest(empty)})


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
    empty = replace(chunk, text="", digest=__import__("hashlib").sha256(b"").hexdigest())
    manifest = make_manifest(empty)
    with pytest.raises(ProvenanceError):
        check([empty], {chunk.key.source: manifest})


def test_context_size_limit(chunk):
    from hashlib import sha256

    huge = "я" * 70000
    big = make_chunk(text=huge, document="big", digest=sha256(("я" * 70000).encode()).hexdigest())
    manifest = make_manifest(big)
    with pytest.raises(ProvenanceError) as info:
        check([big], {big.key.source: manifest})
    assert info.value.reason == "technical_error"
