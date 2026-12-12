"""Сверка утверждений с графом знаний: функциональность, обязательность, единицы."""
from __future__ import annotations

import pytest
from src.filter.domain.knowledge import (
    Claim,
    PredicateSpec,
    VerificationError,
    build_index,
    verify_claims,
    verify_required_claims,
)

from tests.unit.conftest import SPECS, make_fact


def test_claim_confirmed_by_fact():
    verify_claims([Claim("access", "employee", "deadline_days", 3, "day")],
                  build_index([make_fact()]), SPECS)


def test_conflict_reports_evidence():
    index = build_index([make_fact(value=5)])
    with pytest.raises(VerificationError) as info:
        verify_claims([Claim("access", "employee", "deadline_days", 3, "day")], index, SPECS)
    assert info.value.reason == "knowledge_conflict"
    assert info.value.evidence and len(info.value.evidence[0]) == 36


def test_missing_fact_is_unverifiable():
    with pytest.raises(VerificationError) as info:
        verify_claims([Claim("access", "employee", "deadline_days", 3, "day")],
                      build_index([]), SPECS)
    assert info.value.reason == "knowledge_unverifiable"


def test_other_scope_is_unverifiable():
    with pytest.raises(VerificationError):
        verify_claims([Claim("access", "admin", "deadline_days", 3, "day")],
                      build_index([make_fact()]), SPECS)


def test_unknown_predicate_is_unverifiable():
    with pytest.raises(VerificationError) as info:
        verify_claims([Claim("access", "employee", "salary", "100")],
                      build_index([make_fact(predicate="salary", value="100", datatype="string",
                                             unit=None)]), SPECS)
    assert info.value.reason == "knowledge_unverifiable"


def test_wrong_type_is_unverifiable():
    with pytest.raises(VerificationError):
        verify_claims([Claim("access", "employee", "deadline_days", "3", "day")],
                      build_index([make_fact()]), SPECS)


def test_wrong_unit_is_unverifiable():
    """FIX-04: часы не считаются днями, единица сравнивается строго."""
    with pytest.raises(VerificationError):
        verify_claims([Claim("access", "employee", "deadline_days", 3, "hour")],
                      build_index([make_fact()]), SPECS)


def test_arbitrary_unit_rejected_when_policy_has_none():
    specs = {"flag": PredicateSpec(datatype="string", unit=None, functional=True)}
    facts = [make_fact(predicate="flag", value="x", datatype="string", unit=None)]
    verify_claims([Claim("access", "employee", "flag", "x", None)], build_index(facts), specs)
    with pytest.raises(VerificationError):
        verify_claims([Claim("access", "employee", "flag", "x", "day")], build_index(facts), specs)


def test_boolean_not_equal_to_integer():
    specs = {"active": PredicateSpec(datatype="boolean", unit=None, functional=True)}
    facts = [make_fact(predicate="active", value=True, datatype="boolean", unit=None)]
    verify_claims([Claim("access", "employee", "active", True)], build_index(facts), specs)
    with pytest.raises(VerificationError):
        verify_claims([Claim("access", "employee", "active", 1)], build_index(facts), specs)


def test_value_out_of_policy_range_is_unverifiable():
    with pytest.raises(VerificationError):
        verify_claims([Claim("access", "employee", "deadline_days", -1, "day")],
                      build_index([make_fact(value=-1)]), SPECS)


@pytest.mark.parametrize("claimed, stored", [(3, 4), ("abc", "abd"), (True, False)])
def test_any_mismatch_is_conflict(claimed, stored):
    datatype = {int: "integer", str: "string", bool: "boolean"}[type(claimed)]
    specs = {"value": PredicateSpec(datatype=datatype, unit=None, functional=True)}
    facts = [make_fact(predicate="value", value=stored, datatype=datatype, unit=None)]
    with pytest.raises(VerificationError):
        verify_claims([Claim("access", "employee", "value", claimed)], build_index(facts), specs)


def test_nonfunctional_predicate_accepts_any_trusted_value():
    """FIX-01: нефункциональный предикат допускает несколько доверенных значений."""
    specs = {"handler": PredicateSpec(datatype="string", unit=None, functional=False)}
    facts = [make_fact(predicate="handler", value="Иванов", datatype="string", unit=None),
             make_fact(predicate="handler", value="Петров", datatype="string", unit=None)]
    index = build_index(facts)
    verify_claims([Claim("access", "employee", "handler", "Петров")], index, specs)
    with pytest.raises(VerificationError) as info:
        verify_claims([Claim("access", "employee", "handler", "Сидоров")], index, specs)
    assert info.value.reason == "knowledge_conflict"


def test_functional_predicate_with_contradicting_values_conflicts():
    """FIX-02: несколько доверенных значений функционального предиката — конфликт."""
    facts = [make_fact(value=3), make_fact(value=5)]
    with pytest.raises(VerificationError) as info:
        verify_claims([Claim("access", "employee", "deadline_days", 3, "day")],
                      build_index(facts), SPECS)
    assert info.value.reason == "knowledge_conflict"


def test_required_claim_missing_is_unverifiable():
    """FIX-03: обязательное утверждение темы отсутствует."""
    with pytest.raises(VerificationError) as info:
        verify_required_claims([], SPECS, "access")
    assert info.value.reason == "knowledge_unverifiable"


def test_required_claim_is_topic_specific():
    verify_required_claims([], SPECS, "leave")
    verify_required_claims([Claim("leave", "employee", "notice_days", 14, "day")], SPECS, "leave")


def test_invalid_fact_datatype_rejected():
    """Некорректный доверенный факт — ошибка данных, а не отказ документа."""
    with pytest.raises(ValueError):
        build_index([make_fact(datatype="float")])


@pytest.mark.parametrize("changes", [{"unit": "hour"}, {"value": -1}])
def test_bad_trusted_fact_is_technical(changes):
    with pytest.raises(VerificationError) as error:
        verify_claims([Claim("access", "employee", "deadline_days", 3, "day")],
                      build_index([make_fact(**changes)]), SPECS)
    assert error.value.reason == "technical_error"
