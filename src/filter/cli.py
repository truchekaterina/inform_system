"""Точка входа оператора. Команды используют отдельную роль БД и прикладные сервисы.
Импорт, проверка версии, индексация и утверждение доступны как раздельные операции.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from uuid import UUID

from src.common.config import Settings
from src.common.db import Database
from src.filter.repositories.accounts import ROLES, AccountRepository
from src.filter.repositories.admin import AdminRepository
from src.filter.services.auth import hash_password
from src.filter.services.policies import publish_policy


def _db() -> Database:
    """Открывает пул с полномочиями оператора для одной команды обслуживания."""
    settings = Settings.from_env()
    db = Database(settings.require_operator_db(), name="operator")
    db.open()
    return db


def cmd_bootstrap(args: argparse.Namespace) -> int:
    """Передаёт начальные данные и настроенные пароли процедуре подготовки стенда."""
    from scripts.bootstrap import FIXTURES, bootstrap, passwords_from_env, read_json

    users = read_json("users.json", FIXTURES)
    db = _db()
    try:
        summary = bootstrap(db, passwords=passwords_from_env(users))
    finally:
        db.close()
    print(json.dumps(summary.as_dict(), ensure_ascii=False, indent=2))
    return 0


def cmd_users(args: argparse.Namespace) -> int:
    """Выполняет выбранную операцию с учётной записью через репозиторий пользователей."""
    db = _db()
    try:
        repo = AccountRepository(db)
        if args.action == "list":
            with db.transaction(readonly=True) as conn:
                rows = conn.execute("SELECT login, role, active FROM users ORDER BY login").fetchall()
            for login, role, active in rows:
                print(f"{login}\t{role}\t{'active' if active else 'disabled'}")
            return 0
        if args.action in ("create", "password"):
            password = os.environ.get(args.password_env or "")
            if not password:
                print(f"не задан пароль в {args.password_env}", file=sys.stderr)
                return 2
            if args.action == "create":
                print(repo.create(args.login, args.role, hash_password(password)).user_id)
            else:
                repo.set_password(args.login, hash_password(password))
            return 0
        repo.set_active(args.login, args.action == "enable")
        return 0
    finally:
        db.close()


def cmd_policy(args: argparse.Namespace) -> int:
    """Управляет политикой через административный репозиторий."""
    db = _db()
    try:
        admin = AdminRepository(db)
        if args.action == "show":
            row = admin.active_policy()
            if row is None:
                print("активной политики нет")
                return 1
            print(json.dumps({"version_id": str(row["version_id"]), "phrases": row["phrases"],
                              "markers": row["output_markers"], "n": row["n"],
                              "t_seconds": row["t_seconds"],
                              "predicate_specs": row["predicate_specs"]},
                             ensure_ascii=False, indent=2))
            return 0
        with open(args.file, encoding="utf-8") as handle:
            payload = json.load(handle)
        current = admin.active_policy()
        version_id = publish_policy(db,
            phrases=payload["phrases"], markers=payload["markers"], n=int(payload["n"]),
            t_seconds=int(payload["t_seconds"]), predicate_specs=payload["predicate_specs"],
            expected_version_id=current["version_id"] if current else None,
            author_id=None, comment="cli")
        print(version_id)
        return 0
    finally:
        db.close()


def cmd_sources(args: argparse.Namespace) -> int:
    """Изменяет активность указанного источника с фиксацией операции."""
    db = _db()
    try:
        admin = AdminRepository(db)
        if args.action == "list":
            for row in admin.list_sources():
                state = "active" if row["active"] else "disabled"
                print(f"{row['source_id']}\t{state}\t{row['manifest_version']}")
            return 0
        # Изменение состояния доверенного источника — только операторский CLI.
        version = admin.set_source_state(args.source_id, args.action == "enable", actor_id=None)
        print(f"{args.source_id}\t{version}")
        return 0
    finally:
        db.close()


def cmd_outbox(args: argparse.Namespace) -> int:
    """Запускает новый цикл доставки с сохранением прежних попыток и записью аудита."""
    if args.action == "retry":
        try:
            event_id = UUID(args.event_id or "")
        except ValueError:
            print("Для outbox retry укажите --event-id в формате UUID.", file=sys.stderr)
            return 2
    elif args.limit < 1:
        print("Параметр --limit должен быть положительным.", file=sys.stderr)
        return 2
    db = _db()
    try:
        if args.action == "list":
            with db.transaction(readonly=True) as conn:
                rows = conn.execute(
                    "SELECT o.event_id, o.state, o.attempt_count, o.cycle_attempts, o.last_error "
                    "FROM outbox o JOIN security_events e ON e.event_id = o.event_id "
                    "ORDER BY e.created_at DESC, e.event_id DESC LIMIT %s",
                    (args.limit,)).fetchall()
            for row in rows:
                print(f"{row[0]}\t{row[1]}\t{row[2]}\t{row[3]}\t{row[4] or ''}")
            return 0
        with db.transaction() as conn:
            cur = conn.execute(
                "UPDATE outbox SET state = 'pending', cycle_no = cycle_no + 1, "
                "cycle_attempts = 0, next_attempt_at = NULL, lease_until = NULL, "
                "lease_token = NULL, last_error = NULL "
                "WHERE event_id = %s AND state = 'failed'", (event_id,))
            if cur.rowcount:
                conn.execute(
                    "INSERT INTO audit_events (audit_id, created_at, actor_type, action, "
                    "target_id, outcome, details) VALUES (gen_random_uuid(), clock_timestamp(), "
                    "'operator', 'delivery.retry', %s, 'success', '{}'::jsonb)",
                    (str(event_id),))
        if cur.rowcount == 0:
            print("событие не найдено или не в состоянии failed", file=sys.stderr)
            return 1
        return 0
    finally:
        db.close()


def cmd_fts(args: argparse.Namespace) -> int:
    """Сравнение с лексическим поиском. Печатаем только ссылки без допуска и генерации."""
    from src.filter.repositories.snapshot import search_chunks

    db = _db()
    try:
        with db.transaction(readonly=True) as conn:
            chunks = search_chunks(conn, args.topic, args.question)
        for chunk in chunks:
            print(chunk.key.source, chunk.key.document, chunk.key.version)
        if not chunks:
            print("no_context")
        return 0
    finally:
        db.close()


def cmd_vectors(args: argparse.Namespace, model=None) -> int:
    """Вызывает переиндексацию или диагностический поиск без генерации ответа."""
    from src.filter.adapters.e5 import local_model
    from src.filter.services.vector_search import reindex, search

    if model is None:
        model = local_model()
    db = _db()
    try:
        if args.command == "reindex-documents":
            print("Проиндексировано фрагментов:", reindex(db, model))
        else:
            hits = search(db, model, args.question, args.threshold)
            for hit in hits:
                print(hit.document_version_id, hit.ordinal, f"{hit.similarity:.5f}")
            if not hits:
                print("no_context")
        return 0
    finally:
        db.close()


def _prepare_console() -> None:
    """Заменяет непечатаемые символы вместо падения на консоли Windows (cp1251).

    На стандартном выводе Windows символы вне кодовой страницы (стрелки, тире)
    вызывают `UnicodeEncodeError`; справка и сообщения должны выводиться всегда.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="replace")


def cmd_import(args: argparse.Namespace) -> int:
    """Передаёт команду нужному этапу работы с версией. Для утверждения нужны
    идентификатор и отпечаток записи, которую предварительно изучил оператор.
    """
    from src.common.errors import DomainDenial
    from src.filter.adapters.document_text import MAX_UPLOAD, ImportFailure
    from src.filter.domain.manifest import ChunkKey, SnapshotError
    from src.filter.services.document_import import import_draft
    from src.filter.services.document_review import (
        approve_document,
        index_document,
        inspect_document,
    )

    db = _db()
    try:
        if args.command == "inspect-document":
            result = inspect_document(db, args.id)
        elif args.command == "approve-document":
            result = {"manifest": approve_document(db, args.id, args.fingerprint)}
        elif args.command == "index-document":
            from src.filter.adapters.e5 import local_model
            result = {"chunks": index_document(db, args.id, local_model())}
        else:
            # Читаем на один байт больше лимита, чтобы обнаружить превышение.
            # Имя файла служит для проверки формата, открывать путь от пользователя не нужно.
            data = sys.stdin.buffer.read(MAX_UPLOAD + 1)
            key = ChunkKey(args.source, args.document, args.version)
            result = import_draft(db, key, args.topic, args.title, args.name, data,
                                  index=args.index, claims=json.loads(args.claims))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except ImportFailure as error:
        print(str(error), file=sys.stderr)
        return 1
    except (ValueError, SnapshotError, DomainDenial):
        print("Проверьте JSON, срок версии, manifest, политику и факты графа.", file=sys.stderr)
        return 1
    finally:
        db.close()


def build_parser() -> argparse.ArgumentParser:
    """Связывает подкоманды оператора с обработчиками и обязательными параметрами."""
    parser = argparse.ArgumentParser(prog="python -m src.filter.cli",
                                     description="Операторские операции ИС «Вывод -> Реестр»")
    sub = parser.add_subparsers(dest="command", required=True)

    bootstrap = sub.add_parser("bootstrap", help="загрузить fixtures")
    bootstrap.set_defaults(func=cmd_bootstrap)

    draft = sub.add_parser("import-document", help="черновик PDF, DOCX или TXT из stdin")
    for field in ("name", "source", "document", "version", "topic", "title"):
        draft.add_argument("--" + field, required=True)
    draft.add_argument("--index", action="store_true", help="индексировать только эту версию")
    draft.add_argument("--claims", default="[]", help="проверяемые утверждения в JSON")
    draft.set_defaults(func=cmd_import)
    for action, description in {
        "inspect-document": "проверить версию и получить отпечаток для утверждения",
        "approve-document": "утвердить проверенную версию по отпечатку",
        "index-document": "заменить индекс одной версии",
    }.items():
        command = sub.add_parser(action, help=description, description=description)
        command.add_argument("id", type=UUID)
        if action == "approve-document":
            command.add_argument("--fingerprint", required=True)
        command.set_defaults(func=cmd_import)

    users = sub.add_parser("users", help="пользователи")
    users.add_argument("action",
                       choices=["list", "create", "enable", "disable", "password"])
    users.add_argument("--login")
    users.add_argument("--role", choices=ROLES)
    users.add_argument("--password-env")
    users.set_defaults(func=cmd_users)

    policy = sub.add_parser("policy", help="версии политики")
    policy.add_argument("action", choices=["show", "apply"])
    policy.add_argument("--file", default="fixtures/policy.json")
    policy.set_defaults(func=cmd_policy)

    sources = sub.add_parser("sources", help="источники")
    sources.add_argument("action", choices=["list", "enable", "disable"])
    sources.add_argument("source_id", nargs="?")
    sources.set_defaults(func=cmd_sources)

    outbox = sub.add_parser("outbox", help="очередь доставки")
    outbox.add_argument("action", choices=["list", "retry"])
    outbox.add_argument("--event-id")
    outbox.add_argument("--limit", type=int, default=50)
    outbox.set_defaults(func=cmd_outbox)
    from src.filter.services.vector_search import THRESHOLD

    fts = sub.add_parser("fts-compare", help="диагностика FTS по теме без генерации")
    fts.add_argument("topic")
    fts.add_argument("question")
    fts.set_defaults(func=cmd_fts)
    index = sub.add_parser("reindex-documents", help="обновить индекс E5 действующих доверенных версий")
    index.set_defaults(func=cmd_vectors)
    search = sub.add_parser("vector-search", help="поиск кандидатов без допуска")
    search.add_argument("question")
    search.add_argument("--threshold", type=float, default=THRESHOLD)
    search.set_defaults(func=cmd_vectors)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Разбирает аргументы и передаёт код завершения выбранной команды оболочке."""
    _prepare_console()
    parser = build_parser()
    args = parser.parse_args(argv)
    from psycopg import DatabaseError
    from psycopg.errors import DeadlockDetected, SerializationFailure

    from src.common.errors import Conflict, Unavailable, ValidationFailed
    from src.filter.domain.manifest import SnapshotError

    try:
        return args.func(args)
    except (Conflict, ValidationFailed) as exc:
        print(exc, file=sys.stderr)
        return 1
    except SnapshotError:
        print("Проверьте целостность версий и manifest источника.", file=sys.stderr)
        return 1
    except (SerializationFailure, DeadlockDetected):
        print("Конкурирующее изменение. Проверьте состояние и повторите команду.", file=sys.stderr)
        return 1
    except (Unavailable, DatabaseError):
        print("Ошибка базы данных. Проверьте доступность и результат операции.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
