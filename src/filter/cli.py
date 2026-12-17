"""Точка входа оператора. Команды используют отдельную роль БД и прикладные сервисы.
"""
from __future__ import annotations

import argparse
import json
import sys
from uuid import UUID

from src.common.config import Settings
from src.common.db import Database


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
    from src.filter.adapters.embedding import local_model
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


def build_parser() -> argparse.ArgumentParser:
    """Связывает подкоманды оператора с обработчиками и обязательными параметрами."""
    parser = argparse.ArgumentParser(prog="python -m src.filter.cli",
                                     description="Операторские операции ИС «Вывод -> Реестр»")
    sub = parser.add_subparsers(dest="command", required=True)

    bootstrap = sub.add_parser("bootstrap", help="загрузить fixtures")
    bootstrap.set_defaults(func=cmd_bootstrap)

    outbox = sub.add_parser("outbox", help="очередь доставки")
    outbox.add_argument("action", choices=["list", "retry"])
    outbox.add_argument("--event-id")
    outbox.add_argument("--limit", type=int, default=50)
    outbox.set_defaults(func=cmd_outbox)
    from src.filter.adapters.embedding import threshold

    fts = sub.add_parser("fts-compare", help="диагностика FTS по теме без генерации")
    fts.add_argument("topic")
    fts.add_argument("question")
    fts.set_defaults(func=cmd_fts)
    index = sub.add_parser("reindex-documents",
                           help="обновить индекс действующих доверенных версий")
    index.set_defaults(func=cmd_vectors)
    search = sub.add_parser("vector-search", help="поиск кандидатов без допуска")
    search.add_argument("question")
    search.add_argument("--threshold", type=float, default=threshold())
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
