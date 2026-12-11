from base64 import b32decode
from hashlib import sha256
import hmac
import secrets
import struct
from datetime import datetime

from argon2 import PasswordHasher, Type
from argon2.exceptions import VerificationError, InvalidHashError

PASSWORDS = PasswordHasher(type=Type.ID)


def password_matches(encoded: str, password: str) -> bool:
    try:
        return PASSWORDS.verify(encoded, password)
    except (VerificationError, InvalidHashError):
        return False


def token_pair() -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    return token, sha256(token.encode("ascii")).hexdigest()


def verified_step(secret_b32: str, code: str, now: datetime) -> int | None:
    if now.utcoffset() is None or len(code) != 6 or not code.isascii() or not code.isdecimal():
        return None
    key = b32decode(secret_b32)
    current = int(now.timestamp()) // 30
    for step in (current, current - 1, current + 1):
        digest = hmac.digest(key, struct.pack(">Q", step), "sha1")
        offset = digest[-1] & 15
        value = int.from_bytes(digest[offset:offset+4], "big") & 0x7fffffff
        if hmac.compare_digest(f"{value % 1000000:06d}", code):
            return step
    return None
