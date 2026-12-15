"""Операторский импорт файла в filter_db. Связывает извлечение текста с записью
новой версии и аудитом. Диагностический индекс записывается вместе с черновиком.
"""
import re
from uuid import UUID, uuid4

from src.common.canonical import sha256_hex
from src.common.clock import utcnow
from src.common.db import Database
from src.filter.adapters.document_text import ImportFailure, read_upload
from src.filter.domain.manifest import ChunkKey, parse_claims
from src.filter.repositories import documents, vectors
from src.filter.repositories.snapshot import load_facts, load_graph_version, load_manifests
from src.filter.services.document_review import selected_claims


def upload_draft(db: Database, *, source: str, document: str, version: str, topic: str, title: str,
                 name: str, data: bytes, fact_ids: list[str], actor: UUID) -> dict:
    """Старые клиенты API могут передать факты. Новая форма выбирает их при утверждении."""
    claims = []
    if fact_ids:
        with db.transaction(readonly=True, isolation="REPEATABLE READ") as conn:
            facts = load_facts(conn, load_graph_version(conn), utcnow())
            claims = selected_claims(facts, fact_ids)
    code = document or "doc-" + sha256_hex(title.strip().casefold().encode())[:20]
    return import_draft(db, ChunkKey(source, code, version), topic, title, name, data, claims=claims, actor=actor)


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
    # После ожидания автора с тем же номером ON CONFLICT возвращает понятный отказ.
    with db.transaction() as conn:
        if not documents.lock_manifest(conn, key.source):
            raise ImportFailure("Выберите действующий источник.")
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
