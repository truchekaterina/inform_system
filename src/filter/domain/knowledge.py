"""Сверка утверждений выдачи с действующим срезом графа знаний (RDFLib)."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from rdflib import Dataset, Literal, URIRef
from rdflib.namespace import XSD

SCOPE_PREFIX = "urn:scope:"
SUBJECT_PREFIX = "urn:subject:"
PREDICATE_PREFIX = "urn:predicate:"
UNIT_PREFIX = "urn:unit:"

DATATYPES = {"integer": XSD.integer, "string": XSD.string, "boolean": XSD.boolean}


class VerificationError(Exception):
    """Нарушение проверки знаний: причина и ссылки на факты графа."""

    def __init__(self, reason: str, evidence: tuple[str, ...] = ()) -> None:
        super().__init__(reason)
        self.reason = reason
        self.evidence = evidence


@dataclass(frozen=True)
class Claim:
    subject: str
    scope: str
    predicate: str
    value: Any
    unit: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.subject, str) or not self.subject.strip():
            raise ValueError("invalid_claim")
        if not isinstance(self.scope, str) or not self.scope.strip():
            raise ValueError("invalid_claim")
        if not isinstance(self.predicate, str) or not self.predicate.strip():
            raise ValueError("invalid_claim")


@dataclass(frozen=True)
class Fact:
    fact_id: str
    subject: str
    predicate: str
    value: Any
    datatype: str
    unit: str | None
    scope: str
    source_id: str
    document_version_id: str


@dataclass(frozen=True)
class FactsIndex:
    """Срез графа в виде RDF-набора плюс карта доказательств для карточки."""

    dataset: Dataset
    evidence: Mapping[tuple[str, str, str], tuple[str, ...]]


def _normalise(value: Any) -> tuple[str, Any]:
    if isinstance(value, bool):
        return ("boolean", value)
    if isinstance(value, int):
        return ("integer", value)
    if isinstance(value, str):
        return ("string", value)
    return ("other", str(value))


def _literal(value: Any, datatype: str) -> Literal:
    if datatype not in DATATYPES:
        raise ValueError("invalid_datatype")
    if datatype == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("invalid_value")
    elif datatype == "boolean":
        if not isinstance(value, bool):
            raise ValueError("invalid_value")
    elif not isinstance(value, str):
        raise ValueError("invalid_value")
    return Literal(value, datatype=DATATYPES[datatype])


def build_index(facts: Iterable[Fact]) -> FactsIndex:
    dataset = Dataset()
    evidence: dict[tuple[str, str, str], list[str]] = {}
    for fact in facts:
        graph = dataset.graph(URIRef(SCOPE_PREFIX + quote(fact.scope, safe="")))
        subject = URIRef(SUBJECT_PREFIX + quote(fact.subject, safe=""))
        predicate = URIRef(PREDICATE_PREFIX + fact.predicate)
        graph.add((subject, predicate, _literal(fact.value, fact.datatype)))
        if fact.unit:
            graph.add((subject, URIRef(UNIT_PREFIX + fact.predicate), Literal(fact.unit)))
        key = (fact.scope, fact.subject, fact.predicate)
        evidence.setdefault(key, []).append(fact.fact_id)
    return FactsIndex(dataset, {key: tuple(value) for key, value in evidence.items()})


def _spec(specs: Mapping[str, Any], predicate: str) -> Mapping[str, Any]:
    spec = specs.get(predicate)
    if not isinstance(spec, Mapping):
        raise VerificationError("knowledge_unverifiable")
    if spec.get("datatype") not in DATATYPES:
        raise VerificationError("knowledge_unverifiable")
    return spec


def verify_claims(claims: Iterable[Claim], index: FactsIndex,
                  specs: Mapping[str, Any]) -> None:
    """Каждое утверждение должно подтверждаться действующим срезом графа."""
    for claim in claims:
        spec = _spec(specs, claim.predicate)
        expected = _normalise(claim.value)
        if expected[0] != spec["datatype"]:
            raise VerificationError("knowledge_unverifiable")
        if spec.get("unit") is not None and claim.unit != spec["unit"]:
            raise VerificationError("knowledge_unverifiable")

        graph = index.dataset.graph(URIRef(SCOPE_PREFIX + quote(claim.scope, safe="")))
        subject = URIRef(SUBJECT_PREFIX + quote(claim.subject, safe=""))
        predicate = URIRef(PREDICATE_PREFIX + claim.predicate)
        trusted = {_normalise(value.toPython()) for value in graph.objects(subject, predicate)}
        if not trusted:
            raise VerificationError("knowledge_unverifiable")
        units = {str(value) for value in
                 graph.objects(subject, URIRef(UNIT_PREFIX + claim.predicate))}
        if units and claim.unit and units != {claim.unit}:
            raise VerificationError("knowledge_unverifiable")
        if trusted != {expected}:
            raise VerificationError(
                "knowledge_conflict",
                index.evidence.get((claim.scope, claim.subject, claim.predicate), ()))
