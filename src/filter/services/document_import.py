"""Операторский импорт файла в filter_db. Связывает извлечение текста с записью
новой версии и аудитом. По запросу запускает индексацию после фиксации черновика.
"""
import re
from uuid import UUID, uuid4

from src.common.canonical import sha256_hex
from src.common.db import Database
from src.filter.adapters.document_text import ImportFailure, read_upload
from src.filter.domain.manifest import ChunkKey, parse_claims
from src.filter.repositories import documents, vectors
from src.filter.repositories.snapshot import load_manifests


def import_draft(db: Database, key: ChunkKey, topic: str, title: str, name: str,
                 data: bytes, *, index: bool = False, claims: list | None = None,
                 actor: UUID | None = None) -> dict:
    """Создаёт отдельную версию без записи в доверенный manifest.
    При --index версия, фрагменты и аудит фиксируются в одной транзакции.
    """
    if claims is None:
        claims = []
    if not isinstance(claims, list) or len(claims) > 64:
        raise ImportFailure("Нужен массив до 64 утверждений.")
    # Проверяем структуру переданных оператором утверждений. Подтверждение
    # фактов по графу выполняется позднее при утверждении версии.
    parse_claims(claims)
    if (not all(re.fullmatch(r"[a-z0-9._-]{1,64}", value)
                for value in (key.source, key.document, key.version))
            or len(key.version) > 32 or not title.strip() or not title.isprintable()
            or len(title.encode()) > 512):
        raise ImportFailure("Проверьте название и идентификаторы документа.")
    body = read_upload(name, data)
    # Хеш извлечённого текста нужен для сверки версии. Хеш исходного файла
    # в аудите относится к загруженным байтам, включая форматирование.
    digest = sha256_hex(body.encode())
    version = uuid4()
    prepared = None
    if index:
        from src.filter.adapters.e5 import local_model
        from src.filter.services.vector_search import prepare_index

        try:
            prepared = prepare_index(local_model(), version, body)
        except Exception:  # noqa: BLE001 - не выводим данные модели или документа
            raise ImportFailure("Индексация не выполнена. Черновик не создан.") from None
    # Проверки источника, создание версии и аудит должны завершиться вместе.
    # Повторное имя версии не даёт права перезаписать оригинал.
    with db.transaction(isolation="SERIALIZABLE") as conn:
        manifest = load_manifests(conn, (key.source,)).get(key.source)
        if not manifest or not manifest.active:
            raise ImportFailure("Выберите действующий источник.")
        if manifest.entry(key.document, key.version):
            raise ImportFailure("Версия уже зарегистрирована в manifest.")
        if not documents.active_topic(conn, topic):
            raise ImportFailure("Неизвестная или неактивная тема.")
        if not documents.insert_draft(conn, version, key, topic, title.strip(), body, claims, digest):
            raise ImportFailure("Версия уже существует. Выберите новый номер.")
        if prepared:
            vectors.replace(conn, *prepared)
        documents.audit_document(conn, version, "document.import", {
            "format": name.rsplit(".", 1)[1].lower(), "bytes": len(data),
            "file_sha256": sha256_hex(data), "text_sha256": digest,
        }, actor=actor)
    result = {"id": str(version), "Документ": key.document, "Версия": key.version, "SHA-256 текста": digest,
              "Статус": "Ожидает утверждения", "Фрагменты": len(prepared[2]) if prepared else 0}
    return result
