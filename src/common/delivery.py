"""Сообщения v1. На границе API карточка проходит проверку DTO до канонизации."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
import json
from uuid import UUID


def canonical(obj: dict) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def utc(value: datetime) -> str:
    if value.utcoffset() is None:
        raise ValueError("timezone_required")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def envelope(card: dict, attempt: int, key_id: str, sent: datetime) -> dict:
    if type(attempt) is not int or attempt < 1:
        raise ValueError("invalid_attempt")
    return dict(schema_version=1, purpose="request", method="POST", path="/db/v1/cards",
                key_id=key_id, timestamp=utc(sent), attempt_no=attempt,
                event_id=str(UUID(card["event_id"])), payload_hash=sha256(canonical(card)).hexdigest())


def acknowledgement(request: dict, key_id: str, sent: datetime, accepted: datetime,
                    accepted_attempt: int, status: int) -> dict:
    if status not in (200, 201) or not 1 <= accepted_attempt <= request["attempt_no"]:
        raise ValueError("invalid_receipt")
    return dict(schema_version=1, purpose="ack", key_id=key_id, timestamp=utc(sent),
                event_id=request["event_id"], payload_hash=request["payload_hash"],
                attempt_no=request["attempt_no"], accepted_at=utc(accepted),
                accepted_attempt=accepted_attempt, http_status=status)


def sign(expected: dict, key: bytes) -> str:
    if len(key) != 32:
        raise ValueError("invalid_key")
    return hmac.digest(key, canonical(expected), "sha256").hex()


def authentic(expected: dict, signature: str, keys: dict[str, bytes], now: datetime) -> bool:
    """Вызывающий строит expected из локального контракта и выбирает кольцо по направлению."""
    key = keys.get(expected["key_id"])
    if key is None:
        return False
    timestamp = datetime.strptime(expected["timestamp"], "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
    return (abs(now - timestamp) <= timedelta(seconds=60) and signature.isascii()
            and hmac.compare_digest(sign(expected, key), signature))
