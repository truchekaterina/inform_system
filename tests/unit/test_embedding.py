"""Проверки локальной векторизации и ограничений на представление фрагментов."""
import pytest
from src.filter.adapters.embedding import validate
from src.filter.domain.chunking import spans
from src.filter.services.vector_search import search


@pytest.mark.parametrize("value", [0, 2, float("inf"), float("nan")])
def test_bad_norm(value):
    with pytest.raises(ValueError):
        validate([value] + [0.] * 383)


def test_dimensions():
    assert len(validate([1.] + [0.] * 383)) == 384
    with pytest.raises(ValueError):
        validate([1.] + [0.] * 382)


def test_boundaries():
    body = "я" * 800
    offsets = [(i, i + 1) for i in range(len(body))]
    assert spans(body, offsets) == [(0, 300), (250, 550), (500, 800)]
    assert spans(body[:2], offsets[:2]) == [(0, 2)]
    assert spans(body[:280] + "\n" + body[281:], offsets)[0][1] == 281
    with pytest.raises(ValueError):
        spans(" ", [])


@pytest.mark.parametrize("threshold", [-1, 2, float("nan")])
def test_invalid_threshold(threshold):
    with pytest.raises(ValueError):
        search(None, None, "вопрос", threshold)
