"""Публикация политики из административной формы и CLI."""
from collections.abc import Mapping
from typing import Any
from uuid import UUID, uuid4

from src.common.clock import utcnow
from src.common.db import Database
from src.common.errors import Conflict, ValidationFailed
from src.filter.domain.knowledge import FACT_NAMES, incompatible_predicate
from src.filter.domain.policy import PolicySnapshot
from src.filter.repositories.admin import AdminRepository
from src.filter.repositories.snapshot import load_facts, load_graph_version


def policy_view(policy: Mapping[str, Any]) -> dict[str, Any]:
    """Приводит запись `policy_versions` к формату административного API и CLI."""
    return {"version_id": str(policy["version_id"]),
            "created_at": policy["created_at"],
            "created_by": str(policy["created_by"]) if policy["created_by"] else None,
            "phrases": list(policy["phrases"]),
            "markers": list(policy["output_markers"]),
            "n": policy["n"], "t_seconds": policy["t_seconds"],
            "predicate_specs": policy["predicate_specs"],
            "content_hash": policy["content_hash"],
            "active": policy.get("active", True)}


def publish_policy(db: Database, *, phrases: list[str], markers: list[str], n: int, t_seconds: int,
                   predicate_specs: Mapping[str, Any], expected_version_id: UUID | None,
                   author_id: UUID | None, comment: str | None = None) -> UUID:
    candidate = PolicySnapshot.create(
        {"phrases": phrases, "markers": markers, "n": n, "t_seconds": t_seconds,
         "predicate_specs": predicate_specs}, version_id=uuid4())
    repo = AdminRepository(db)
    # Правка графа и публикация используют общий замок до фиксации. Если отпустить
    # его после сверки, другой автор успеет заменить проверенную версию.
    with db.transaction() as conn:
        if repo.lock_policy(conn) != expected_version_id:
            raise Conflict("Политика была изменена. Сравните параметры или обновите страницу.")
        graph = load_graph_version(conn)
        facts = load_facts(conn, graph, utcnow()) if graph else ()
        if not facts:
            raise ValidationFailed("Нет действующих эталонных фактов. Публикация остановлена.")
        invalid = incompatible_predicate(facts, candidate.predicates)
        if invalid is not None:
            label = FACT_NAMES.get(invalid, invalid)
            raise ValidationFailed(f"Правило «{label}» несовместимо с действующим графом. "
                                   "Проверьте наличие правила, тип, единицу измерения и границы.")
        repo.activate(conn, candidate, author_id, comment)
    return candidate.version_id
