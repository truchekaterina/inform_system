"""Темы, уровни и справочник причин."""
from __future__ import annotations

import pytest
from src.filter.domain import refusal_rules
from src.filter.domain.refusal_rules import RuleError, level_for_count, validate_window
from src.filter.domain.topics import Topic


def test_topic_validation():
    with pytest.raises(ValueError):
        Topic("a", "A", ("",))
    with pytest.raises(ValueError):
        Topic("", "A", ("x",))


def test_levels():
    assert level_for_count(1, 3) == "L3"
    assert level_for_count(2, 3) == "L3"
    assert level_for_count(3, 3) == "L4"
    assert level_for_count(4, 3) == "L4"


@pytest.mark.parametrize("n, t", [(0, 60), (1, 60), (101, 60), (3, 0), (3, 86401)])
def test_window_validation(n, t):
    with pytest.raises(RuleError):
        validate_window(n, t)


def test_window_validation_ok():
    validate_window(3, 60)


def test_level_for_count_rejects_zero():
    with pytest.raises(RuleError):
        level_for_count(0, 3)


def test_stage_and_level_catalog():
    assert refusal_rules.stage_for("danger_phrase") == "phrase"
    assert refusal_rules.stage_for("topic_burst") == "phrase"
    assert refusal_rules.stage_for("no_context") == "search"
    assert refusal_rules.stage_for("source_disabled") == "provenance"
    assert refusal_rules.stage_for("knowledge_conflict") == "knowledge"
    assert refusal_rules.stage_for("output_blocked") == "output"
    assert refusal_rules.stage_for("technical_error") == "system"
    assert refusal_rules.level_for("danger_phrase") == "L3"
    assert refusal_rules.level_for("topic_burst") == "L4"
    assert refusal_rules.level_for("no_context") is None
    with pytest.raises(refusal_rules.UnknownReason):
        refusal_rules.stage_for("unknown")
