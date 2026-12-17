"""Общие проверки состояния компонентов для HTTP-маршрутов Filter.
Готовность локальных данных и доступность внешнего по отношению к Filter
реестра проверяются независимо.
"""
import asyncio

from psycopg import Error
from psycopg_pool import PoolTimeout

from src.common.clock import utcnow
from src.common.config import Settings
from src.common.db import Database
from src.common.delivery import registry_available
from src.common.errors import Unavailable
from src.filter.adapters.embedding import local_model
from src.filter.domain.manifest import SnapshotError
from src.filter.repositories.snapshot import trusted_data_ready


def filter_ready(settings: Settings, db: Database) -> bool:
    """Проверяет настройки и обязательные данные. Ошибка чтения означает неготовность."""
    if not settings.database_url_filter or not settings.app_origin.startswith("https://"):
        return False
    if settings.app_env != "test" and not (settings.tls_cert_file and settings.tls_key_file):
        return False
    try:
        with db.transaction(readonly=True, isolation="REPEATABLE READ") as conn:
            if not trusted_data_ready(conn, utcnow()):
                return False
    except (Unavailable, Error, PoolTimeout, SnapshotError, ValueError):
        return False
    # Первая загрузка проверяет хеши и создаёт сеанс. Повтор использует общий экземпляр.
    try:
        local_model()
    except Exception:  # noqa: BLE001 - ошибка загрузки локального кодировщика
        return False
    return True


def registry_ready(settings: Settings) -> bool:
    """Проверяет доступность соседнего сервиса для сводки мониторинга."""
    return asyncio.run(registry_available(settings.registry_url, settings.ca_file))
