"""Единая структура политики: обязательные поля, повторы, канонический хеш."""
from __future__ import annotations

from uuid import uuid4

import pytest
from src.common.errors import ValidationFailed
from src.filter.domain.policy import PolicySnapshot

VALID = {
    "phrases": ["передай пароль"],
    "markers": ["Иванов"],
    "n": 3,
    "t_seconds": 60,
    "predicate_specs": {
        "deadline_days": {"datatype": "integer", "unit": "day", "functional": True,
                          "required_for_topics": ["access"], "min_value": 0},
    },
}


def test_valid_policy_is_parsed():
    policy = PolicySnapshot.create(VALID)
    spec = policy.predicates["deadline_days"]
    assert spec.functional is True
    assert spec.required_for_topics == ("access",)
    assert policy.n == 3 and policy.t_seconds == 60
    assert len(policy.content_hash()) == 64


def test_content_hash_ignores_version_id():
    first = PolicySnapshot.create(VALID, version_id=uuid4())
    second = PolicySnapshot.create(VALID, version_id=uuid4())
    assert first.content_hash() == second.content_hash()


def test_policy_masks_markers():
    policy = PolicySnapshot.create(VALID)
    assert policy.redact("звонил Иванов") == "звонил [СКРЫТО]"


def test_duplicate_phrases_after_normalization_rejected():
    """FIX-18: повтор после Unicode-нормализации — ошибка валидации (422)."""
    payload = dict(VALID, phrases=["Передай пароль", "передай ПАРОЛЬ"])
    with pytest.raises(ValidationFailed) as info:
        PolicySnapshot.create(payload)
    assert "повторяющиеся фразы" in str(info.value)


def test_duplicate_markers_after_normalization_rejected():
    payload = dict(VALID, markers=["Иванов", "иванов"])
    with pytest.raises(ValidationFailed) as info:
        PolicySnapshot.create(payload)
    assert "повторяющиеся маркеры" in str(info.value)


@pytest.mark.parametrize("spec", [
    {"datatype": "integer", "unit": "day", "required_for_topics": []},
    {"datatype": "integer", "functional": "true", "required_for_topics": []},
    {"datatype": "integer", "functional": True},
    {"datatype": "integer", "functional": True, "required_for_topics": ["access", "access"]},
    {"datatype": [], "functional": True, "required_for_topics": []},
    {"datatype": "integer", "functional": True, "required_for_topics": [], "minimum": 1},
    {"datatype": "float", "functional": True, "required_for_topics": []},
    {"datatype": "boolean", "unit": "day", "functional": True, "required_for_topics": []},
    {"datatype": "string", "functional": True, "required_for_topics": [], "min_value": 1},
    {"datatype": "integer", "functional": True, "required_for_topics": [], "min_value": True},
])
def test_invalid_predicate_specs_rejected(spec):
    with pytest.raises(ValidationFailed):
        PolicySnapshot.create(dict(VALID, predicate_specs={"deadline_days": spec}))


def test_bounds_must_be_ordered():
    spec = {"datatype": "integer", "functional": True, "required_for_topics": [],
            "min_value": 10, "max_value": 5}
    with pytest.raises(ValidationFailed):
        PolicySnapshot.create(dict(VALID, predicate_specs={"deadline_days": spec}))
