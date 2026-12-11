"""Сверка утверждений с графом знаний (RDFLib)."""
from __future__ import annotations

import pytest

from src.filter.domain.knowledge import (Claim, Fact, VerificationError, build_index,
                                         verify_claims)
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
    with pytest.raises(VerificationError):
        verify_claims([Claim("access", "employee", "deadline_days", 3, "hour")],
                      build_index([make_fact()]), SPECS)


def test_boolean_not_equal_to_integer():
    specs = {"active": {"datatype": "boolean"}}
    facts = [make_fact(predicate="active", value=True, datatype="boolean", unit=None)]
    verify_claims([Claim("access", "employee", "active", True)], build_index(facts), specs)
    with pytest.raises(VerificationError):
        verify_claims([Claim("access", "employee", "active", 1)], build_index(facts), specs)


@pytest.mark.parametrize("claimed, stored", [(3, 4), ("abc", "abd"), (True, False)])
def test_any_mismatch_is_conflict(claimed, stored):
    datatype = {int: "integer", str: "string", bool: "boolean"}[type(claimed)]
    specs = {"value": {"datatype": datatype}}
    facts = [make_fact(predicate="value", value=stored, datatype=datatype, unit=None)]
    with pytest.raises(VerificationError):
        verify_claims([Claim("access", "employee", "value", claimed)], build_index(facts), specs)


def test_invalid_fact_datatype_rejected():
    with pytest.raises(ValueError):
        build_index([Fact(fact_id="1", subject="s", predicate="p", value=1, datatype="float",
                          unit=None, scope="employee", source_id="s",
                          document_version_id="00000000-0000-0000-0000-000000000000")])
