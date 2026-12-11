"""Логи не должны содержать пароли, токены, ключи и полные опасные контексты."""
from __future__ import annotations

import logging
import sys


SENSITIVE_KEYS = ("password", "token", "csrf", "key", "secret", "authorization", "cookie")


class SafeFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        low = text.lower()
        for marker in SENSITIVE_KEYS:
            if f"{marker}=" in low:
                return text.split("|")[0].strip() + " | запись содержит чувствительный ключ и усечена"
        return text


def configure(level: int = logging.INFO) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(SafeFormatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s"))
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)