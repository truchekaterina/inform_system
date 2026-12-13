"""Токены сессии и защиты от CSRF. Генерирует случайные значения,
вычисляет их хеши для хранения и сравнивает представленные данные.
"""
from __future__ import annotations

import hmac
import secrets
from base64 import urlsafe_b64encode
from hashlib import sha256

TOKEN_BYTES = 32


def new_token(nbytes: int = TOKEN_BYTES) -> str:
    """Генерирует независимое случайное значение для сессии или защиты от CSRF."""
    return urlsafe_b64encode(secrets.token_bytes(nbytes)).decode("ascii").rstrip("=")


def token_hash(token: str) -> str:
    """Готовит отпечаток токена для поиска в БД без хранения исходного значения."""
    return sha256(token.encode("utf-8")).hexdigest()


def equal(left: bytes | str, right: bytes | str) -> bool:
    """Сравнивает значения через compare_digest, избегая раннего выхода по первому отличию."""
    if isinstance(left, str):
        left = left.encode("utf-8")
    if isinstance(right, str):
        right = right.encode("utf-8")
    return hmac.compare_digest(left, right)
