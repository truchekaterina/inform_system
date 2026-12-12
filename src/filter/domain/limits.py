"""Числовые границы предметной области: единственный источник значений.

Значения дублируются в CHECK-ограничениях PostgreSQL осознанно: граница БД
защищает данные независимо от того, каким кодом они записаны.
"""
from __future__ import annotations

MAX_PHRASES = 100
MAX_MARKERS = 100
MAX_PHRASE_LENGTH = 256
MAX_QUESTION_LENGTH = 4096
MAX_ANSWER_CHARS = 1200
MAX_CONTEXT_BYTES = 64 * 1024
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
