"""Ограничения размеров и количества элементов предметной области.
Некоторые границы повторены в CHECK PostgreSQL, чтобы база независимо
от прикладного кода отклоняла некорректные записи.
"""
from __future__ import annotations

MAX_PHRASES = 100
MAX_MARKERS = 100
MAX_PHRASE_LENGTH = 256
MAX_QUESTION_LENGTH = 4096
MAX_ANSWER_CHARS = 1200
MAX_CONTEXT_BYTES = 64 * 1024
MAX_UPLOAD = 5 * 1024 * 1024
MAX_DOCUMENT_BYTES = 16 * 1024
MAX_CONTEXT_DOCUMENTS = 1024
TOP_K = 3
MAX_EXCERPT_LENGTH = 512
MAX_EVIDENCE_REFS = 100
MAX_PRIOR_EVENTS = 1000
MAX_TOPICS = 200
MAX_KEYWORDS = 200
MAX_KEYWORD_LENGTH = 128
MIN_SERIES_N = 2
MAX_SERIES_N = 100
MIN_SERIES_T = 1
MAX_SERIES_T = 86400


def format_bytes(size: int) -> str:
    """Размер в байтах для подсказок интерфейса: «5 МиБ», «16 КиБ»."""
    for unit, factor in (("МиБ", 1024 * 1024), ("КиБ", 1024)):
        if size >= factor and size % factor == 0:
            return f"{size // factor} {unit}"
    return f"{size} Б"


def form_limits() -> dict[str, int | str]:
    """Границы загрузки и серии с подписями для форм администратора и их скриптов."""
    return {"upload_bytes": MAX_UPLOAD, "upload_label": format_bytes(MAX_UPLOAD),
            "document_label": format_bytes(MAX_DOCUMENT_BYTES),
            "min_n": MIN_SERIES_N, "max_n": MAX_SERIES_N,
            "min_t": MIN_SERIES_T, "max_t": MAX_SERIES_T}
