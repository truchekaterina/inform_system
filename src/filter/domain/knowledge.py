"""Сверка утверждений выдачи с действующим срезом графа знаний (RDFLib).

Срез графа — RDF-набор, в котором каждый факт является отдельным узлом `urn:fact:...`
со своим значением, типом, единицей измерения и сведениями о происхождении.
Именованный граф объединяет факты одной версии графа и одной версии документа:

    urn:graph:<graph_version>:document:<document_version_id>

Такое представление не смешивает значения и единицы измерения разных фактов и
сохраняет происхождение каждого факта вместе с ним.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import quote
from uuid import UUID

from rdflib import RDF, Dataset, Literal, URIRef
from rdflib.namespace import XSD

FACT_PREFIX = "urn:fact:"
GRAPH_PREFIX = "urn:graph:"
FACT_TYPE = URIRef("urn:class:Fact")
HAS_SUBJECT = URIRef("urn:field:subject")
HAS_PREDICATE = URIRef("urn:field:predicate")
HAS_SCOPE = URIRef("urn:field:scope")
HAS_VALUE = URIRef("urn:field:value")
HAS_DATATYPE = URIRef("urn:field:datatype")
HAS_UNIT = URIRef("urn:field:unit")
FROM_SOURCE = URIRef("urn:field:source")
DOCUMENT_VERSION = URIRef("urn:field:document_version")
GRAPH_VERSION = URIRef("urn:field:graph_version")
VALID_FROM = URIRef("urn:field:valid_from")
VALID_TO = URIRef("urn:field:valid_to")

DATATYPES = {"integer": XSD.integer, "string": XSD.string, "boolean": XSD.boolean}


class VerificationError(Exception):
    """Нарушение проверки знаний: причина и ссылки на факты графа."""

    def __init__(self, reason: str, evidence: tuple[str, ...] = ()) -> None:
        super().__init__(reason)
        self.reason = reason
        self.evidence = evidence


@dataclass(frozen=True)
class Claim:
    """Утверждение версии документа, которое ещё предстоит подтвердить по графу."""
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
        if self.unit is not None and (not isinstance(self.unit, str) or not self.unit.strip()):
            raise ValueError("invalid_claim")


@dataclass(frozen=True)
class PredicateSpec:
    """Правило предиката: тип, единица измерения, функциональность, обязательность."""

    datatype: str
    unit: str | None
    functional: bool
    required_for_topics: tuple[str, ...] = ()
    min_value: int | None = None
    max_value: int | None = None

    def as_dict(self) -> dict[str, Any]:
        """Сериализует спецификацию предиката вместе с заданными границами значений."""
        data: dict[str, Any] = {"datatype": self.datatype, "unit": self.unit,
                                "functional": self.functional,
                                "required_for_topics": list(self.required_for_topics)}
        if self.min_value is not None:
            data["min_value"] = self.min_value
        if self.max_value is not None:
            data["max_value"] = self.max_value
        return data


@dataclass(frozen=True)
class Fact:
    """Доверенная запись графа с областью применимости и происхождением."""
    fact_id: str
    subject: str
    predicate: str
    value: Any
    datatype: str
    unit: str | None
    scope: str
    source_id: str
    document_version_id: str
    graph_version: UUID
    valid_from: datetime
    valid_to: datetime | None


@dataclass(frozen=True)
class FactsIndex:
    """Срез графа в виде RDF-набора плюс карта доказательств для карточки."""

    dataset: Dataset
    evidence: Mapping[tuple[str, str, str], tuple[str, ...]]


def _normalise(value: Any) -> tuple[str, Any]:
    """Тип значения; `True` не считается целым числом 1, `"3"` — числом 3."""
    if isinstance(value, bool):
        return ("boolean", value)
    if isinstance(value, int):
        return ("integer", value)
    if isinstance(value, str):
        return ("string", value)
    return ("other", str(value))


def _literal(value: Any, datatype: str) -> Literal:
    """RDF-литерал значения; некорректный доверенный факт — ошибка данных."""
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


def _graph_uri(fact: Fact) -> URIRef:
    return URIRef(f"{GRAPH_PREFIX}{fact.graph_version}:"
                  f"document:{quote(fact.document_version_id, safe='')}")


def build_index(facts: Iterable[Fact]) -> FactsIndex:
    """Строит RDF-срез: один узел факта со значением, единицей и происхождением."""
    dataset = Dataset()
    evidence: dict[tuple[str, str, str], list[str]] = {}
    for fact in facts:
        # Именованный граф сохраняет происхождение. Значение и единицу связываем
        # с одним узлом факта, чтобы не смешать атрибуты разных записей.
        graph = dataset.graph(_graph_uri(fact))
        node = URIRef(FACT_PREFIX + quote(fact.fact_id, safe=""))
        graph.add((node, RDF.type, FACT_TYPE))
        graph.add((node, HAS_SUBJECT, Literal(fact.subject)))
        graph.add((node, HAS_PREDICATE, Literal(fact.predicate)))
        graph.add((node, HAS_SCOPE, Literal(fact.scope)))
        graph.add((node, HAS_VALUE, _literal(fact.value, fact.datatype)))
        graph.add((node, HAS_DATATYPE, Literal(fact.datatype)))
        if fact.unit is not None:
            graph.add((node, HAS_UNIT, Literal(fact.unit)))
        graph.add((node, FROM_SOURCE, Literal(fact.source_id)))
        graph.add((node, DOCUMENT_VERSION, Literal(fact.document_version_id)))
        graph.add((node, GRAPH_VERSION, Literal(str(fact.graph_version))))
        graph.add((node, VALID_FROM, Literal(fact.valid_from, datatype=XSD.dateTime)))
        if fact.valid_to is not None:
            graph.add((node, VALID_TO, Literal(fact.valid_to, datatype=XSD.dateTime)))
        evidence.setdefault((fact.scope, fact.subject, fact.predicate), []).append(fact.fact_id)
    return FactsIndex(dataset, {key: tuple(value) for key, value in evidence.items()})


def _spec(specs: Mapping[str, PredicateSpec], predicate: str) -> PredicateSpec:
    spec = specs.get(predicate)
    if not isinstance(spec, PredicateSpec):
        raise VerificationError("knowledge_unverifiable")
    return spec


def _trusted(index: FactsIndex, claim: Claim, spec: PredicateSpec) -> list[tuple[Any, str | None]]:
    """Доверенные значения предиката в области действия вместе с единицей измерения."""
    result: list[tuple[Any, str | None]] = []
    for graph in index.dataset.graphs():
        for node in graph.subjects(HAS_SCOPE, Literal(claim.scope)):
            if (node, HAS_SUBJECT, Literal(claim.subject)) not in graph:
                continue
            if (node, HAS_PREDICATE, Literal(claim.predicate)) not in graph:
                continue
            values = list(graph.objects(node, HAS_VALUE))
            units = list(graph.objects(node, HAS_UNIT))
            types = list(graph.objects(node, HAS_DATATYPE))
            if (len(values) != 1 or not isinstance(values[0], Literal)
                    or values[0].datatype != DATATYPES[spec.datatype]
                    or types != [Literal(spec.datatype)] or len(units) > 1
                    or (units and not isinstance(units[0].toPython(), str))):
                raise ValueError("invalid_trusted_fact")
            result.append((values[0].toPython(), str(units[0]) if units else None))
    return result


def _in_range(value: Any, spec: PredicateSpec) -> bool:
    if spec.min_value is not None and value < spec.min_value:
        return False
    return not (spec.max_value is not None and value > spec.max_value)


def _checked_value(value: Any, unit: str | None, spec: PredicateSpec,
                   reason: str) -> tuple[str, Any]:
    """Проверяет тип, единицу и диапазон перед сопоставлением значений."""
    kind, value = _normalise(value)
    if (kind != spec.datatype or unit != spec.unit
            or (kind == "integer" and not _in_range(value, spec))):
        raise VerificationError(reason)
    return kind, value


def validate_trusted_fact(fact: Fact, spec: PredicateSpec) -> None:
    """Проверяет сам эталон по спецификации, чтобы ошибочный факт не стал основанием допуска."""
    if fact.datatype != spec.datatype:
        raise VerificationError("technical_error")
    _checked_value(fact.value, fact.unit, spec, "technical_error")


FACT_NAMES = {
    "deadline_days": "Срок исполнения", "notice_days": "Срок уведомления",
    "condition": "Обязательное условие", "department": "Ответственное подразделение",
    "permission": "Разрешение", "device_limit": "Лимит устройств",
}


def incompatible_predicate(facts: Iterable[Fact], specs: Mapping[str, PredicateSpec]) -> str | None:
    """Проверяем эталоны по тем же типам, единицам и границам, что при допуске."""
    for fact in facts:
        try:
            validate_trusted_fact(fact, _spec(specs, fact.predicate))
        except (VerificationError, ValueError):
            return fact.predicate
    return None


def required_predicates(specs: Mapping[str, PredicateSpec], topic_id: str) -> set[str]:
    """Определяет обязательные для темы предикаты по активной политике."""
    return {name for name, spec in specs.items() if topic_id in spec.required_for_topics}


def verify_required_claims(claims: Iterable[Claim], specs: Mapping[str, PredicateSpec],
                           topic_id: str) -> None:
    """Обязательные для темы предикаты должны присутствовать в утверждениях документа."""
    missing = required_predicates(specs, topic_id) - {claim.predicate for claim in claims}
    if missing:
        raise VerificationError("knowledge_unverifiable")


def verify_claims(claims: Iterable[Claim], index: FactsIndex,
                  specs: Mapping[str, PredicateSpec]) -> None:
    """Каждое утверждение должно подтверждаться действующим срезом графа."""
    for claim in claims:
        spec = _spec(specs, claim.predicate)
        expected = _checked_value(claim.value, claim.unit, spec, "knowledge_unverifiable")
        trusted = {_checked_value(item, unit, spec, "technical_error")
                   for item, unit in _trusted(index, claim, spec)}
        # Отсутствие подтверждения отличается от противоречия. В обоих случаях
        # генерация запрещена, но в журнале сохраняются разные причины.
        if not trusted:
            raise VerificationError("knowledge_unverifiable")
        # Для многозначного свойства достаточно одного совпадения. Дополнительное
        # значение однозначного свойства создаёт конфликт даже при наличии ожидаемого.
        conflict = (trusted != {expected} if spec.functional else expected not in trusted)
        if conflict:
            raise VerificationError(
                "knowledge_conflict",
                index.evidence.get((claim.scope, claim.subject, claim.predicate), ()))

