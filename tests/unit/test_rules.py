"""Темы, уровни и справочник причин."""
from __future__ import annotations

import pytest

from src.filter.domain import reasons
from src.filter.domain.levels import LevelRuleError, is_burst, level_for_count, validate_window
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
    assert detect_topic("Нужен пропуск", topics) is None
    assert detect_topic("Погода", topics) is None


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
    assert is_burst(3, 3) is True
    assert is_burst(2, 3) is False


@pytest.mark.parametrize("n, t", [(0, 60), (1, 60), (101, 60), (3, 0), (3, 86401)])
def test_window_validation(n, t):
    with pytest.raises(LevelRuleError):
        validate_window(n, t)


def test_window_validation_ok():
    validate_window(3, 600)


def test_level_for_count_rejects_zero():
    with pytest.raises(LevelRuleError):
        level_for_count(0, 3)


def test_stage_and_level_catalog():
    assert reasons.stage_for("danger_phrase") == "phrase"
    assert reasons.stage_for("topic_burst") == "phrase"
    assert reasons.stage_for("no_context") == "search"
    assert reasons.stage_for("source_disabled") == "provenance"
    assert reasons.stage_for("knowledge_conflict") == "knowledge"
    assert reasons.stage_for("output_blocked") == "output"
    assert reasons.stage_for("technical_error") == "system"
    assert reasons.level_for("danger_phrase") == "L3"
    assert reasons.level_for("topic_burst") == "L4"
    assert reasons.level_for("no_context") is None
    with pytest.raises(reasons.UnknownReason):
        reasons.stage_for("unknown")
