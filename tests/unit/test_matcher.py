"""Поиск опасных фраз: нормализация, перекрытия, границы."""
from __future__ import annotations

import pytest

from src.filter.domain.matcher import Match, find_phrase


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
