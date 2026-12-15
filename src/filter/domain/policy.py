"""Единая структура политики: проверка, канонический хеш и снимок активной версии.

Одна и та же проверка используется при создании новой версии, операторском импорте,
загрузке активной политики и расчёте канонического хеша, поэтому отдельные схемы
политики в CLI, API и репозитории не нужны.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from src.common.canonical import canonical_hash
from src.common.errors import ValidationFailed
from src.filter.domain.knowledge import DATATYPES, PredicateSpec
from src.filter.domain.limits import MAX_MARKERS, MAX_PHRASE_LENGTH, MAX_PHRASES
from src.filter.domain.matcher import folded, redact_markers
from src.filter.domain.refusal_rules import RuleError, validate_window

DUPLICATE_PHRASES = "Список содержит повторяющиеся фразы"
DUPLICATE_MARKERS = "Список содержит повторяющиеся маркеры"


@dataclass(frozen=True)
class PolicySnapshot:
    """Проверенная политика: списки, параметры правила C и правила графа."""

    version_id: UUID
    phrases: tuple[str, ...]
    markers: tuple[str, ...]
    n: int
    t_seconds: int
    predicates: Mapping[str, PredicateSpec]

    def redact(self, text: str) -> str:
        """Маскирует маркеры по версии политики, выбранной для этого обращения."""
        return redact_markers(text, self.markers)

    def specs(self) -> dict[str, dict[str, Any]]:
        """Правила графа в JSON-виде для хранения и канонического хеша."""
        return {name: spec.as_dict() for name, spec in self.predicates.items()}

    def content_hash(self) -> str:
        """Хеш содержимого без UUID и отметок времени."""
        return canonical_hash({"phrases": list(self.phrases), "markers": list(self.markers),
                               "n": self.n, "t_seconds": self.t_seconds,
                               "predicate_specs": self.specs()})

    @classmethod
    def create(cls, payload: Mapping[str, Any], *,
               version_id: UUID | None = None) -> PolicySnapshot:
        """Проверяет параметры новой политики и собирает согласованный набор правил."""
        if not isinstance(payload, Mapping):
            raise ValidationFailed("Недопустимая политика")
        phrases = _text_list(payload.get("phrases"), limit=MAX_PHRASES,
                             duplicate=DUPLICATE_PHRASES)
        markers = _text_list(payload.get("markers"), limit=MAX_MARKERS,
                             duplicate=DUPLICATE_MARKERS)
        n = payload.get("n")
        t_seconds = payload.get("t_seconds")
        if isinstance(n, bool) or not isinstance(n, int) \
                or isinstance(t_seconds, bool) or not isinstance(t_seconds, int):
            raise ValidationFailed("Недопустимые параметры правила серии")
        try:
            validate_window(n, t_seconds)
        except RuleError as exc:
            raise ValidationFailed(f"Недопустимые параметры правила серии: {exc}") from None
        return cls(version_id=version_id or uuid4(), phrases=phrases, markers=markers, n=n,
                   t_seconds=t_seconds,
                   predicates=parse_predicates(payload.get("predicate_specs")))


def _text_list(raw: Any, *, limit: int, duplicate: str) -> tuple[str, ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, str) or not 1 <= len(raw) <= limit:
        raise ValidationFailed("Недопустимое число элементов списка политики")
    items: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip() or len(item) > MAX_PHRASE_LENGTH:
            raise ValidationFailed("Недопустимое значение в списке политики")
        items.append(item)
    normalized = [folded(item) for item in items]
    if len(normalized) != len(set(normalized)):
        raise ValidationFailed(duplicate)
    return tuple(items)


def parse_predicates(raw: Any) -> dict[str, PredicateSpec]:
    if not isinstance(raw, Mapping) or not raw:
        raise ValidationFailed("Недопустимые правила графа")
    result: dict[str, PredicateSpec] = {}
    for name, spec in raw.items():
        if not isinstance(name, str) or not name.strip():
            raise ValidationFailed("Недопустимое имя предиката")
        if not isinstance(spec, Mapping):
            raise ValidationFailed(f"Недопустимое правило предиката {name}")
        datatype = spec.get("datatype")
        if set(spec) - {"datatype", "unit", "functional", "required_for_topics",
                        "min_value", "max_value"}:
            raise ValidationFailed(f"Неизвестный параметр предиката {name}")
        if not isinstance(datatype, str) or datatype not in DATATYPES:
            raise ValidationFailed(f"Недопустимый тип предиката {name}")
        # functional обязателен: значение по умолчанию скрыло бы ошибку конфигурации.
        if not isinstance(spec.get("functional"), bool):
            raise ValidationFailed(f"Не задан признак functional у предиката {name}")
        topics = spec.get("required_for_topics")
        if not isinstance(topics, Sequence) or isinstance(topics, str) or not all(
                isinstance(item, str) and item.strip() for item in topics):
            raise ValidationFailed(f"Недопустимый список тем предиката {name}")
        if len(set(topics)) != len(topics):
            raise ValidationFailed(f"Повторяющиеся темы предиката {name}")
        unit = spec.get("unit")
        if unit is not None:
            if not isinstance(unit, str) or not unit.strip():
                raise ValidationFailed(f"Недопустимая единица измерения предиката {name}")
            if datatype == "boolean":
                raise ValidationFailed(
                    f"Логический предикат {name} не может иметь единицу измерения")
        min_value = _bound(spec, "min_value", name)
        max_value = _bound(spec, "max_value", name)
        if datatype != "integer" and (min_value is not None or max_value is not None):
            raise ValidationFailed(f"Границы допустимы только для целого предиката {name}")
        if min_value is not None and max_value is not None and min_value > max_value:
            raise ValidationFailed(f"Недопустимые границы предиката {name}")
        result[name] = PredicateSpec(datatype=datatype, unit=unit,
                                     functional=spec["functional"],
                                     required_for_topics=tuple(topics),
                                     min_value=min_value, max_value=max_value)
    return result


def _bound(spec: Mapping[str, Any], key: str, name: str) -> int | None:
    value = spec.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationFailed(f"Недопустимое значение {key} предиката {name}")
    return value

