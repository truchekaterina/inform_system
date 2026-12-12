"""Темы, уровни и справочник причин."""
from __future__ import annotations

import pytest
from src.filter.domain import refusal_rules
from src.filter.domain.refusal_rules import RuleError, level_for_count, validate_window
from src.filter.domain.topics import Topic, detect_topic


def test_detect_topic_prefers_priority():
    topics = [Topic("access", "Пропуска", ("пропуск",), priority=1),
              Topic("hr", "Кадры", ("отпуск", "пропуск"), priority=5)]
    assert detect_topic("Как оформить пропуск?", topics) == "hr"


def test_detect_topic_prefers_longer_keyword_on_tie():
    topics = [Topic("a", "A", ("отпуск",), priority=1),
              Topic("b", "B", ("отпускные",), priority=1)]
    assert detect_topic("Когда отпускные?", topics) == "b"


def test_detect_topic_ignores_inactive_and_absent():
    topics = [Topic("a", "A", ("пропуск",), active=False)]
    assert detect_topic("Нужен пропуск", topics) == "other"
    assert detect_topic("Погода", topics) == "other"


def test_undefined_topic_uses_fallback():
    """FIX-16: при отсутствии совпадений определяется запасная тема `other`."""
    topics = [Topic("access", "Пропуска", ("пропуск",), priority=10)]
    assert detect_topic("Как оформить командировку?", topics) == "other"


def test_detect_topic_casefolds():
    topics = [Topic("a", "A", ("ПРОПУСК",))]
    assert detect_topic("нужен пропуск", topics) == "a"


@pytest.mark.parametrize("question", ["", "   ", None])
def test_detect_topic_rejects_empty(question):
    with pytest.raises(ValueError):
        detect_topic(question, [])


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
