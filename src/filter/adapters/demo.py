"""Демонстрационная векторизация без внешних моделей и без сети.

В smoke-поставке роль локального кодировщика выполняет детерминированное
хэширование нормализованных лексем в 384 координаты. Это не языковая модель
и не RAG: вектор отражает только совпадение слов демонстрационного набора.
Поэтому ответы шаблонного генератора помечаются как демонстрационные,
а доменный допуск, проверка происхождения и выходной контроль не обходятся.
"""
from __future__ import annotations

import re
from hashlib import blake2b
from math import sqrt
from threading import Lock

MODEL = "demo-lexical-hash"
# sha1(b"vr-demo-embedding-v1"): фиксирует ревизию демонстрационного кодировщика.
REVISION = "7fa99f8058b24b45ae46bff760a28801e5faa6cc"
DIMENSIONS = 384
# Экспериментально подобранный порог для лексических векторов демонстрационного набора.
THRESHOLD = 0.25
MAX_TOKENS = 512

_WORDS = re.compile(r"[0-9A-Za-zА-Яа-яЁё]+")
_SLOTS = DIMENSIONS - 1
_EMPTY_AXIS = DIMENSIONS - 1
_STOP = frozenset(["и", "в", "во", "на", "для", "по", "с", "со", "что", "как", "сколько", "какой", "какая", "какие", "каков", "каково", "нужно", "нужен", "нужна", "можно", "ли", "не", "а", "о", "об", "от", "до", "за", "из", "к", "у", "это", "этот", "эта", "эти", "быть", "является", "при", "же", "бы", "или", "то", "его", "её", "их", "мы", "вы", "он", "она", "они", "там", "тут", "так", "только", "уже", "еще", "ещё", "но", "да", "нет", "чем", "чего", "кому", "кого", "тем", "того", "этом", "такой", "таких", "через", "после", "перед", "между", "также", "если", "где", "куда", "откуда", "почему", "зачем", "кем", "свой", "своя", "свое", "свои", "мой", "моя", "мое", "мои", "наш", "наша", "наше", "наши", "ваш", "ваша", "ваше", "ваши", "своей", "своих"])
_ENDINGS = tuple(sorted(["иями", "ями", "ами", "ого", "ему", "ому", "ыми", "ими", "ения", "ению", "ением", "ении", "ение", "ется", "ются", "ать", "ять", "ить", "еть", "ешь", "ишь", "ует", "ают", "яют", "ость", "ости", "ка", "ки", "ку", "ке", "кой", "кам", "ками", "ов", "ев", "ью", "ия", "ию", "ии", "а", "я", "о", "е", "у", "ю", "ы", "и", "ь", "й", "ом", "ем", "ам", "ям", "ах", "ях", "ой", "ей", "ий", "ый", "ая", "яя", "ое", "ее", "ие", "ые", "ую", "юю"], key=len, reverse=True))


def _stem(word: str) -> str:
    """Отсекает типичное окончание, оставляя основу не короче трёх букв."""
    for ending in _ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            return word[: -len(ending)]
    return word


def _tokens(words: list[str]) -> set[str]:
    result = set()
    for word in words:
        value = word.casefold().replace("ё", "е")
        if value in _STOP or len(value) < 2:
            continue
        result.add(_stem(value))
    return result


class DemoEmbedding:
    """Интерфейс локального кодировщика (offsets/query/passages) без моделей."""

    def offsets(self, text: str) -> list[tuple[int, int]]:
        """Границы слов исходного текста для воспроизводимой разбивки фрагментов."""
        return [match.span() for match in _WORDS.finditer(text)]

    def query(self, text: str) -> list[float]:
        return self._vector(text)

    def passages(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(text) for text in texts]

    @staticmethod
    def _vector(text: str) -> list[float]:
        words = _WORDS.findall(text)
        if len(words) > MAX_TOKENS:
            raise ValueError("Превышен лимит демонстрационного кодировщика")
        vector = [0.0] * DIMENSIONS
        tokens = _tokens(words)
        if not tokens:
            # Пустой запрос не должен пересекаться с векторами документов.
            vector[_EMPTY_AXIS] = 1.0
            return vector
        for token in sorted(tokens):
            digest = blake2b(token.encode("utf-8"), digest_size=8).digest()
            slot = int.from_bytes(digest[:4], "little") % _SLOTS
            vector[slot] += 1.0 if digest[4] & 1 else -1.0
        norm = sqrt(sum(value * value for value in vector))
        if norm == 0:
            vector[_EMPTY_AXIS] = 1.0
            return vector
        return [value / norm for value in vector]


_model: DemoEmbedding | None = None
_load_lock = Lock()


def local_model() -> DemoEmbedding:
    """Демонстрационный кодировщик создаётся один раз и разделяется потоками процесса."""
    global _model
    with _load_lock:
        if _model is None:
            _model = DemoEmbedding()
        return _model
