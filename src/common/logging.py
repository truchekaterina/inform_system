"""Логи не должны содержать пароли, токены, ключи и полные опасные контексты."""
from __future__ import annotations

import logging
import sys

SENSITIVE_KEYS = ("password", "token", "csrf", "key", "secret", "authorization", "cookie")


class SafeFormatter(logging.Formatter):
    """Скрывает записи с известными признаками секретов. Произвольный текст не обезличивает."""
    def format(self, record: logging.LogRecord) -> str:
        """Ищет маркеры в уже отформатированной строке сообщения."""
        text = super().format(record)
        low = text.lower()
        for marker in SENSITIVE_KEYS:
            if f"{marker}=" in low:
                return text.split("|")[0].strip() + " | запись содержит чувствительный ключ и усечена"
        return text


def configure(level: int = logging.INFO) -> None:
    """Настраивает вывод служебных сообщений процесса."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(SafeFormatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s"))
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)


def get_logger(name: str) -> logging.Logger:
    """Связывает служебные сообщения с компонентом, который их формирует."""
    return logging.getLogger(name)