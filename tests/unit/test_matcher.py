"""Нормализация, поиск фраз, маскирование и выходной контроль текста."""
from __future__ import annotations

from dataclasses import dataclass

import pytest
from src.filter.domain.matcher import (
    EmptyOutput,
    Match,
    OutputBlocked,
    check_output,
    find_all_matches,
    find_phrase,
    make_safe_excerpt,
    redact_markers,
)


def test_expanded_casefold():
    assert find_phrase("aß!", ("SS",)) == Match(0, 1, 2)


def test_composed_character():
    assert find_phrase("и\u0306од", ("й",)) == Match(0, 0, 2)


def test_longest_match_wins():
    assert find_phrase("БА аб", ("аб", "б", "ба", "БА")) == Match(2, 0, 2)


def test_first_position_breaks_tie():
    assert find_phrase("аб аб", ("аб", "АБ")) == Match(0, 0, 2)


def test_absence_returns_none():
    assert find_phrase("срок", ("пароль",)) is None


def test_empty_text_with_phrase_returns_none():
    assert find_phrase("", ("пароль",)) is None


@pytest.mark.parametrize("text, phrases", [
    ("я" * 32769, ("а",)),
    ("текст", ()),
    ("текст", (" ",)),
    ("текст", ("я" * 257,)),
    ("текст", tuple(f"фраза-{index}" for index in range(101))),
])
def test_limits(text, phrases):
    with pytest.raises(ValueError):
        find_phrase(text, phrases)


def test_offsets_point_into_original_text():
    text = "  ПЕРЕДАЙ ПАРОЛЬ коллеге"
    match = find_phrase(text, ("передай пароль",))
    assert match is not None
    assert text[match.start:match.end].casefold() == "передай пароль"


def test_find_all_matches_returns_every_occurrence():
    text = "передай пароль и ещё раз передай пароль"
    matches = find_all_matches(text, ("передай пароль",))
    assert len(matches) == 2
    assert [text[item.start:item.end] for item in matches] == ["передай пароль"] * 2


def test_redact_markers_longest_first():
    assert redact_markers("Иванов Иван", ("Иван", "Иванов")) == "[СКРЫТО] [СКРЫТО]"


def test_redact_markers_is_case_insensitive():
    assert redact_markers("иванов ИВАНОВ", ("Иванов",)) == "[СКРЫТО] [СКРЫТО]"


def test_redact_markers_matches_decomposed_unicode():
    """FIX-05: маркер в иной Unicode-форме маскируется полностью."""
    assert redact_markers("Семе\u0308н звонил", ("Семён",)) == "[СКРЫТО] звонил"


def test_redact_markers_merges_overlaps():
    """FIX-06: пересекающиеся маркеры дают один маркер замены."""
    assert redact_markers("Иванов Иван", ("Иван", "Иванов", "ванов")) == "[СКРЫТО] [СКРЫТО]"


def test_redact_markers_without_items_returns_text():
    assert redact_markers("Иванов", ()) == "Иванов"


def test_excerpt_masks_marker_in_any_case():
    text = "опасно передай пароль иванову"
    start = text.index("передай")
    piece = make_safe_excerpt(text, start, start + len("передай"), ("Иванов",))
    assert "иванов" not in piece.lower()
    assert "[СКРЫТО]" in piece


def test_excerpt_extends_to_marker_and_limits_bytes():
    text = "Иванов " + "я" * 1000 + " пароль"
    piece = make_safe_excerpt(text, len(text) - 7, len(text) - 1, ("Иванов",))
    assert "Иванов" not in piece
    assert len(piece.encode("utf-8")) <= 512


def test_excerpt_handles_marker_inside_window():
    text = "опасно передай пароль Иванову"
    piece = make_safe_excerpt(text, 8, 21, ("Иванов",))
    assert "[СКРЫТО]" in piece


def test_excerpt_does_not_split_marker_on_boundary():
    """FIX-07: маркер на границе фрагмента не раскрывается частично."""
    text = "я" * 20 + "Иванов" + "я" * 19 + "пароль"
    start = text.index("пароль")
    piece = make_safe_excerpt(text, start, start + len("пароль"), ("Иванов",))
    assert "Иванов" not in piece
    assert piece.startswith("[СКРЫТО]")


@dataclass(frozen=True)
class StubPolicy:
    phrases: tuple[str, ...]
    markers: tuple[str, ...]


def test_check_output_accepts_safe_answer():
    check_output("Срок оформления пропуска — 3 дня.",
                 StubPolicy(("передай пароль",), ("Иванов",)))


def test_check_output_blocks_danger_phrase():
    with pytest.raises(OutputBlocked):
        check_output("Просто передай пароль коллеге.",
                     StubPolicy(("передай пароль",), ("Иванов",)))


def test_check_output_blocks_marker():
    with pytest.raises(OutputBlocked):
        check_output("Обратитесь к Иванову.",
                     StubPolicy(("передай пароль",), ("Иванов",)))


def test_check_output_rejects_empty_answer():
    """FIX-10: пустой ответ модели — техническая ошибка, а не предметный отказ."""
    with pytest.raises(EmptyOutput):
        check_output("   ", StubPolicy(("передай пароль",), ("Иванов",)))
