"""Настройки окружения. Служебные ключи Registry читаются из файлов."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


class ConfigError(RuntimeError):
    """Конфигурация не позволяет запускать сервис."""


MIN_SECRET_BYTES = 32


def _optional(name: str) -> str | None:
    value = os.environ.get(name)
    return value.strip() if value and value.strip() else None


def read_secret(path: str | None, name: str) -> bytes | None:
    """Читает секрет из файла. Отсутствие файла не маскируется."""
    if not path:
        return None
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return None
    value = raw.strip()
    if len(value) < MIN_SECRET_BYTES:
        raise ConfigError(f"секрет {name} короче {MIN_SECRET_BYTES} байт")
    return value


@dataclass(frozen=True)
class Settings:
    """Конфигурация процесса. Обязательные подключения зависят от его роли."""
    app_env: str
    host: str
    port: int
    app_origin: str
    registry_url: str | None
    database_url_filter: str | None
    database_url_worker: str | None
    database_url_operator: str | None
    database_url_registry: str | None
    read_key_file: str | None
    write_key_file: str | None
    tls_cert_file: str | None
    tls_key_file: str | None
    ca_file: str | None
    worker_poll_seconds: float
    worker_lease_seconds: float = 15.0
    worker_retry_delay_seconds: float = 1.0
    worker_max_cycle_attempts: int = 2

    def __post_init__(self) -> None:
        if not 0 < self.worker_lease_seconds <= 3600:
            raise ConfigError("WORKER_LEASE_SECONDS вне диапазона 1..3600")
        if not 0 <= self.worker_retry_delay_seconds <= 3600:
            raise ConfigError("WORKER_RETRY_DELAY_SECONDS вне диапазона 0..3600")
        if not 1 <= self.worker_max_cycle_attempts <= 2:
            raise ConfigError("WORKER_MAX_CYCLE_ATTEMPTS вне диапазона 1..2")

    @classmethod
    def from_env(cls) -> Settings:
        """Читает параметры окружения процесса."""
        return cls(
            app_env=os.environ.get("APP_ENV", "local"),
            host=os.environ.get("HOST", "127.0.0.1"),
            port=int(os.environ.get("PORT", "8443")),
            app_origin=os.environ.get("APP_ORIGIN", "https://localhost:8443").rstrip("/"),
            registry_url=_optional("REGISTRY_URL"),
            database_url_filter=_optional("DATABASE_URL_FILTER"),
            database_url_worker=_optional("DATABASE_URL_WORKER"),
            database_url_operator=_optional("DATABASE_URL_OPERATOR"),
            database_url_registry=_optional("DATABASE_URL_REGISTRY"),
            read_key_file=_optional("SERVICE_READ_KEY_FILE"),
            write_key_file=_optional("SERVICE_WRITE_KEY_FILE"),
            tls_cert_file=_optional("TLS_CERT_FILE"),
            tls_key_file=_optional("TLS_KEY_FILE"),
            ca_file=_optional("CA_FILE"),
            worker_poll_seconds=float(os.environ.get("WORKER_POLL_SECONDS", "1")),
            worker_lease_seconds=float(os.environ.get("WORKER_LEASE_SECONDS", "15")),
            worker_retry_delay_seconds=float(os.environ.get("WORKER_RETRY_DELAY_SECONDS", "1")),
            worker_max_cycle_attempts=int(os.environ.get("WORKER_MAX_CYCLE_ATTEMPTS", "2")),
        )

    def require_filter_db(self) -> str:
        """Требует подключение прикладной роли Filter при запуске API."""
        if not self.database_url_filter:
            raise ConfigError("не задан DATABASE_URL_FILTER")
        return self.database_url_filter

    def require_worker_db(self) -> str:
        """Требует подключение для обслуживания очереди в filter_db."""
        if not self.database_url_worker:
            raise ConfigError("не задан DATABASE_URL_WORKER")
        return self.database_url_worker

    def require_operator_db(self) -> str:
        """Проверяет наличие отдельного подключения для команд оператора."""
        if not self.database_url_operator:
            raise ConfigError("не задан DATABASE_URL_OPERATOR")
        return self.database_url_operator

    def require_registry_db(self) -> str:
        """Требует подключение к базе реестра для обработки карточек."""
        if not self.database_url_registry:
            raise ConfigError("не задан DATABASE_URL_REGISTRY")
        return self.database_url_registry

    def read_key(self) -> bytes | None:
        """Загружает служебный ключ для чтения данных реестра."""
        return read_secret(self.read_key_file, "ключ чтения Registry")

    def write_key(self) -> bytes | None:
        """Загружает служебный ключ для передачи карточек."""
        return read_secret(self.write_key_file, "ключ записи Registry")
