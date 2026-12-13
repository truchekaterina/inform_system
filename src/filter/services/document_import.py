"""Операторский импорт не меняет manifest, граф и разрешения передачи."""
import re
from uuid import uuid4

from psycopg.types.json import Jsonb

from src.common.canonical import sha256_hex
from src.common.db import Database
from src.filter.adapters.document_text import ImportFailure, read_upload
from src.filter.domain.manifest import ChunkKey
from src.filter.repositories.snapshot import _claims, load_manifests


def import_draft(db: Database, key: ChunkKey, topic: str, title: str, name: str,
                 data: bytes, *, index: bool = False, claims: list | None = None) -> dict:
    if claims is None:
        claims = []
    if not isinstance(claims, list) or len(claims) > 64:
        raise ImportFailure("Нужен массив до 64 утверждений.")
    _claims(claims)
    if (not all(re.fullmatch(r"[a-z0-9._-]{1,64}", value)
                for value in (key.source, key.document, key.version))
            or len(key.version) > 32 or not title.strip() or not title.isprintable()
            or len(title.encode()) > 512):
        raise ImportFailure("Проверьте название и идентификаторы документа.")
    body = read_upload(name, data)
    digest = sha256_hex(body.encode())
    version = uuid4()
    with db.transaction(isolation="SERIALIZABLE") as conn:
        manifest = load_manifests(conn, (key.source,)).get(key.source)
        if not manifest or not manifest.active:
            raise ImportFailure("Выберите действующий источник.")
        if manifest.entry(key.document, key.version):
            raise ImportFailure("Версия уже зарегистрирована в manifest.")
        if not conn.execute("SELECT 1 FROM topics WHERE topic_id=%s AND active", (topic,)).fetchone():
            raise ImportFailure("Неизвестная или неактивная тема.")
        added = conn.execute(
            "INSERT INTO documents (document_version_id, document_id, version_id, source_id, "
            "topic_id, title, body, claims, claimed_hash, indexed_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,now()) ON CONFLICT DO NOTHING",
            (version, key.document, key.version, key.source, topic, title.strip(), body, Jsonb(claims), digest))
        if not added.rowcount:
            raise ImportFailure("Версия уже существует. Выберите новый номер.")
        conn.execute(
            "INSERT INTO audit_events (audit_id, created_at, actor_type, action, target_id, "
            "outcome, details) VALUES (%s,now(),'operator','document.import',%s,'success',%s)",
            (uuid4(), str(version), Jsonb({"format": name.rsplit(".", 1)[1].lower(),
                                         "bytes": len(data), "file_sha256": sha256_hex(data),
                                         "text_sha256": digest})))
    result = {"id": str(version), "Документ": key.document, "Версия": key.version, "SHA-256 текста": digest,
              "Статус": "Ожидает утверждения", "Фрагменты": 0}
    if index:
        from src.filter.adapters.e5 import local_model
        from src.filter.services.vector_search import index_versions

        try:
            result["Фрагменты"] = index_versions(db, local_model(), [(version, body)])
        except Exception:  # noqa: BLE001 - черновик уже зафиксирован отдельно
            raise ImportFailure("Черновик сохранён. Индексация не выполнена.") from None
    return result
