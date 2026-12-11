"""Токены сессий, CSRF и сравнение служебных ключей."""
from __future__ import annotations

from base64 import urlsafe_b64encode
from hashlib import sha256
import hmac
import secrets


TOKEN_BYTES = 32


def new_token(nbytes: int = TOKEN_BYTES) -> str:
    return urlsafe_b64encode(secrets.token_bytes(nbytes)).decode("ascii").rstrip("=")


def token_hash(token: str) -> str:
    return sha256(token.encode("utf-8")).hexdigest()


def equal(left: bytes | str, right: bytes | str) -> bool:
    if isinstance(left, str):
        left = left.encode("utf-8")
    if isinstance(right, str):
        right = right.encode("utf-8")
    return hmac.compare_digest(left, right)


def new_key() -> bytes:
    return secrets.token_bytes(32)