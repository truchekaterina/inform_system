"""Смещения в символах исходной строки, правая граница не включается."""
from dataclasses import dataclass
from uuid import UUID, uuid5


@dataclass(frozen=True)
class Candidate:
    """Совпадение в индексе до сверки с оригиналом и проверки доверия."""
    chunk_id: UUID
    document_version_id: UUID
    ordinal: int
    start: int
    end: int
    body: str
    chunk_hash: str
    similarity: float


def fragment_id(version: UUID, ordinal: int, start: int, digest: str) -> UUID:
    """Воспроизводит идентификатор фрагмента по версии, позиции и хешу текста."""
    return uuid5(version, f"{ordinal}:{start}:{digest}")


def spans(body: str, offsets: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Строит перекрывающиеся интервалы символов по границам токенов.
    Одинаковая разбивка при записи и допуске позволяет обнаружить подмену координат.
    """
    if not offsets or not body.strip():
        raise ValueError("Документ без текста")
    result = []
    start = 0
    i = 0
    while i + 300 < len(offsets):
        # В последних 40 токенах предпочитаем границу абзаца или предложения.
        stop = i + 300
        for j in range(stop, stop - 40, -1):
            boundary = body[offsets[j - 1][0]:offsets[j][0] + 1]
            if "\n" in boundary or boundary.rstrip().endswith((".", "!", "?")):
                stop = j
                break
        end = offsets[stop][0]
        i = stop - 50
        next_start = offsets[i][0]
        if not start < next_start <= end:
            raise ValueError("Некорректные границы токенов")
        result.append((start, end))
        start = next_start
    result.append((start, len(body)))
    return result
