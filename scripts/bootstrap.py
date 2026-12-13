"""Наполнение filter_db эталонными темами, политикой, источниками и пользователями."""
from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from psycopg.types.json import Jsonb
from src.common.canonical import canonical_hash, parse_utc, sha256_hex
from src.common.db import Database
from src.common.errors import ValidationFailed
from src.filter.domain.policy import PolicySnapshot
from src.filter.repositories.snapshot import parse_manifest
from src.filter.services.auth import hash_password

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
PASSWORD_ENV_PREFIX = "BOOTSTRAP_"  # nosec B105 - префикс имён переменных, не пароль


@dataclass
class Summary:
    """Счётчики операций подготовки стенда для отчёта оператору."""
    topics: int = 0
    users: list[str] = field(default_factory=list)
    policy_version: UUID | None = None
    sources: list[str] = field(default_factory=list)
    documents: int = 0
    facts: int = 0
    graph_version: UUID | None = None

    def as_dict(self) -> dict[str, Any]:
        """Подготавливает итоговые счётчики для вывода командой."""
        return {"topics": self.topics, "users": self.users,
                "policy_version": str(self.policy_version) if self.policy_version else None,
                "sources": self.sources, "documents": self.documents, "facts": self.facts,
                "graph_version": str(self.graph_version) if self.graph_version else None}


def _read(name: str, directory: Path) -> Any:
    path = directory / name
    if not path.exists():
        raise ValidationFailed(f"нет файла {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def _document_uuid(source_id: str, document_id: str, version_id: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"doc:{source_id}:{document_id}:{version_id}")


def _fact_uuid(source_id: str, document_id: str, version_id: str, subject: str,
               predicate: str) -> UUID:
    return uuid5(NAMESPACE_URL,
                 f"fact:{source_id}:{document_id}:{version_id}:{subject}:{predicate}")


def passwords_from_env(users: list[dict[str, str]]) -> dict[str, str]:
    """Получает начальные пароли отдельно от описаний учебных пользователей."""
    result = {}
    for user in users:
        name = f"{PASSWORD_ENV_PREFIX}{user['login'].upper()}_PASSWORD"
        value = os.environ.get(name)
        if value:
            result[user["login"]] = value
    return result


def _upsert_topics(conn, topics: list[dict[str, Any]]) -> int:
    """Согласует серверный справочник тем с начальными данными."""
    for topic in topics:
        conn.execute(
            "INSERT INTO topics (topic_id, name, keywords, priority, active) "
            "VALUES (%s, %s, %s, %s, true) "
            "ON CONFLICT (topic_id) DO UPDATE SET name = EXCLUDED.name, "
            "keywords = EXCLUDED.keywords, priority = EXCLUDED.priority",
            (topic["topic_id"], topic["name"], Jsonb(topic["keywords"]), int(topic["priority"])))
    return len(topics)


def _upsert_users(conn, users: list[dict[str, str]], passwords: Mapping[str, str],
                  now: datetime, summary: Summary) -> UUID | None:
    """Подготавливает учётные записи из описаний пользователей и заданных паролей."""
    admin_id = None
    for user in users:
        login = user["login"]
        existing = conn.execute("SELECT user_id FROM users WHERE login = %s", (login,)).fetchone()
        if existing:
            if user["role"] == "admin":
                admin_id = existing[0]
            continue
        password = passwords.get(login)
        if not password:
            raise ValidationFailed(
                f"не задан пароль для {login} "
                f"(ожидается {PASSWORD_ENV_PREFIX}{login.upper()}_PASSWORD)")
        user_id = uuid5(NAMESPACE_URL, f"user:{login}")
        conn.execute(
            "INSERT INTO users (user_id, login, role, password_hash, active, created_at) "
            "VALUES (%s, %s, %s, %s, true, %s)",
            (user_id, login, user["role"], hash_password(password), now))
        summary.users.append(login)
        if user["role"] == "admin":
            admin_id = user_id
    return admin_id



def _policy_is_current(specs: Any) -> bool:
    """Структура политики v5: у каждого предиката есть functional и список тем."""
    return (isinstance(specs, dict) and bool(specs) and all(
        isinstance(spec, dict) and isinstance(spec.get("functional"), bool)
        and isinstance(spec.get("required_for_topics"), list)
        for spec in specs.values()))


def _ensure_policy(conn, policy: dict[str, Any], admin_id: UUID | None, now: datetime,
                   summary: Summary) -> None:
    """Активная политика нужной структуры сохраняется, старая заменяется новой версией.

    Исторические версии не перезаписываются: создаётся новая версия, предыдущая
    деактивируется. Первый запуск (активной версии ещё нет) — отдельный сценарий.
    """
    row = conn.execute("SELECT version_id, predicate_specs FROM policy_versions "
                       "WHERE active").fetchone()
    if row is not None and _policy_is_current(row[1]):
        summary.policy_version = row[0]
        return
    version_id = uuid5(NAMESPACE_URL, "policy:fixtures:v5")
    candidate = PolicySnapshot.create(policy, version_id=version_id)
    conn.execute("UPDATE policy_versions SET active = false WHERE active")
    conn.execute(
        "INSERT INTO policy_versions (version_id, created_by, created_at, phrases, "
        "output_markers, n, t_seconds, predicate_specs, content_hash, active) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, true) ON CONFLICT (version_id) DO NOTHING",
        (version_id, admin_id, now, Jsonb(list(candidate.phrases)),
         Jsonb(list(candidate.markers)), candidate.n, candidate.t_seconds,
         Jsonb(candidate.specs()), candidate.content_hash()))
    conn.execute("UPDATE policy_versions SET active = true WHERE version_id = %s",
                 (version_id,))
    summary.policy_version = version_id


def _import_documents(conn, corpus: dict[str, Any], now: datetime,
                      summary: Summary) -> dict[str, list[dict[str, Any]]]:
    """Вставляет версии с рассчитанными хешами, сохраняя ранее созданные записи."""
    by_source: dict[str, list[dict[str, Any]]] = {}
    for document in corpus["documents"]:
        document_uuid = _document_uuid(document["source_id"], document["document_id"],
                                       document["version_id"])
        body_hash = sha256_hex(document["body"].encode("utf-8"))
        cur = conn.execute(
            "INSERT INTO documents (document_version_id, document_id, version_id, source_id, "
            "topic_id, title, body, claims, claimed_hash, indexed_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
            (document_uuid, document["document_id"], document["version_id"],
             document["source_id"], document["topic_id"], document["title"], document["body"],
             Jsonb(document["claims"]), body_hash, now))
        summary.documents += cur.rowcount
        by_source.setdefault(document["source_id"], []).append(document)
    return by_source


def _import_facts(conn, corpus: dict[str, Any], now: datetime, summary: Summary) -> None:
    """Готовит начальную версию графа и указатель на неё."""
    row = conn.execute("SELECT graph_version FROM graph_meta").fetchone()
    if row:
        summary.graph_version = row[0]
        return
    graph_version = uuid5(NAMESPACE_URL, "graph:fixtures:v1")
    _insert_facts(conn, corpus, graph_version, summary)
    conn.execute("INSERT INTO graph_meta (singleton, graph_version, updated_at) "
                 "VALUES (true, %s, %s)", (graph_version, now))
    summary.graph_version = graph_version


def _insert_facts(conn, corpus: dict[str, Any], graph_version: UUID, summary: Summary) -> None:
    """Связывает загружаемые факты с конкретной версией графа."""
    for fact in corpus["facts"]:
        document = next((item for item in corpus["documents"]
                         if item["source_id"] == fact["source_id"]
                         and item["document_id"] == fact["document_id"]
                         and item["version_id"] == fact["version_id"]), None)
        if document is None:
            raise ValidationFailed("факт ссылается на отсутствующий документ")
        conn.execute(
            "INSERT INTO knowledge_facts (fact_id, graph_version, subject, predicate, object, "
            "datatype, unit, scope, valid_from, valid_to, source_id, document_version_id, "
            "immutable_version) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NULL, %s, %s, %s)",
            (_fact_uuid(fact["source_id"], fact["document_id"], fact["version_id"],
                        fact["subject"], fact["predicate"]),
             graph_version, fact["subject"], fact["predicate"], Jsonb(fact["value"]),
             fact["datatype"], fact.get("unit"), fact["scope"],
             parse_utc(document["valid_from"]), fact["source_id"],
             _document_uuid(fact["source_id"], fact["document_id"], fact["version_id"]),
             document["version_id"]))
        summary.facts += 1



def _upsert_sources(conn, corpus: dict[str, Any],
                    by_source: dict[str, list[dict[str, Any]]], now: datetime,
                    summary: Summary) -> None:
    """Собирает manifest из подготовленных документов с привязкой к источнику."""
    for source in corpus["sources"]:
        manifest_version = uuid5(NAMESPACE_URL, f"manifest:fixtures:{source['source_id']}:v1")
        documents = [{
            "document_id": document["document_id"],
            "version_id": document["version_id"],
            "content_sha256": sha256_hex(document["body"].encode("utf-8")),
            "claims": document["claims"],
            "state": document["state"],
            "valid_from": document["valid_from"],
            "valid_to": document["valid_to"],
            "scope": document["claims"][0]["scope"],
        } for document in by_source.get(source["source_id"], [])]
        manifest = {"version": str(manifest_version), "documents": documents}
        digest = canonical_hash(manifest)
        active = bool(source.get("active", True))
        parse_manifest(source["source_id"], manifest, manifest_version, digest, active)
        # Повторный запуск стенда не должен откатывать операторское утверждение.
        if conn.execute(
            "SELECT 1 FROM audit_events a JOIN documents d ON d.document_version_id::text=a.target_id "
            "WHERE a.action='document.approve' AND a.actor_type='operator' AND d.source_id=%s LIMIT 1",
            (source["source_id"],)).fetchone():
            continue
        updated = conn.execute(
            "INSERT INTO sources (source_id, name, active, manifest, manifest_version, "
            "updated_at, manifest_hash) VALUES (%s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (source_id) DO UPDATE SET manifest = EXCLUDED.manifest, "
            "manifest_version = EXCLUDED.manifest_version, "
            "manifest_hash = EXCLUDED.manifest_hash, updated_at = EXCLUDED.updated_at "
            "WHERE NOT (sources.manifest @> %s)",
            (source["source_id"], source["name"], active,
             Jsonb(manifest), manifest_version, now, digest,
             Jsonb({"documents": [{"state": "archived"}]})))
        if not updated.rowcount:
            raise ValidationFailed("Для archived требуется решение оператора о замене или отзыве")
        summary.sources.append(source["source_id"])


def bootstrap(db: Database, *, directory: Path = FIXTURES,
              passwords: Mapping[str, str] | None = None) -> Summary:
    """Выполняет начальную настройку filter_db из набора файлов и возвращает сводку."""
    passwords = dict(passwords or {})
    topics = _read("topics.json", directory)
    policy = _read("policy.json", directory)
    corpus = _read("corpus.json", directory)
    users = _read("users.json", directory)
    summary = Summary()
    now = datetime.now(UTC)
    with db.transaction() as conn:
        summary.topics = _upsert_topics(conn, topics)
        admin_id = _upsert_users(conn, users, passwords, now, summary)
        _ensure_policy(conn, policy, admin_id, now, summary)
        by_source = _import_documents(conn, corpus, now, summary)
        _import_facts(conn, corpus, now, summary)
        _upsert_sources(conn, corpus, by_source, now, summary)
    return summary


def main() -> None:
    """Запускает подготовку данных с операторским подключением."""
    from src.common.config import Settings

    settings = Settings.from_env()
    db = Database(settings.require_operator_db(), name="operator")
    db.open()
    try:
        users = _read("users.json", FIXTURES)
        summary = bootstrap(db, passwords=passwords_from_env(users))
    finally:
        db.close()
    print(json.dumps(summary.as_dict(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
