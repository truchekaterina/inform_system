"""Проверки поиска и безопасного экспорта."""
import pytest
from src.filter.domain.questions import search_text
from src.registry.app import _csv_cell


@pytest.mark.parametrize("query", ["сколько делать пропуск", "Как долго оформляется пропуск?"])
def test_pass_duration(query):
    assert search_text(query) == "Какой срок оформления пропуска?"


def test_search_keeps_other_topics_and_sensitive_terms():
    for text in ("сколько делать пропуск паспорт", "сколько ждать пропуск после утери", "сколько делать пиццу"):
        assert search_text(text) == text


@pytest.mark.parametrize("prefix", ["=", " +", "-", "@", chr(9), "＝"])
def test_export_text(prefix):
    assert _csv_cell(prefix + "1").startswith("'")
    assert _csv_cell("public") == "public"
