"""Администрирование: политика (rules), источники, документы, факты, очередь."""
from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

from src.common.errors import NotFound
from src.filter.api.deps import Core, admin_session, get_core, staff_session
from src.filter.api.security import require_csrf, require_origin
from src.filter.domain.limits import (
    MAX_MARKERS,
    MAX_PHRASES,
    MAX_SERIES_N,
    MAX_SERIES_T,
    MIN_SERIES_N,
    MIN_SERIES_T,
)
from src.filter.repositories.accounts import Session

router = APIRouter()


class PolicyIn(BaseModel):
    """Полная политика новой версии и ожидаемая активная версия (ТЗ §10)."""

    model_config = ConfigDict(extra="forbid")

    expected_version_id: UUID
    phrases: list[str] = Field(min_length=1, max_length=MAX_PHRASES)
    markers: list[str] = Field(min_length=1, max_length=MAX_MARKERS)
    n: int = Field(ge=MIN_SERIES_N, le=MAX_SERIES_N)
    t_seconds: int = Field(ge=MIN_SERIES_T, le=MAX_SERIES_T)
    predicate_specs: dict[str, dict[str, Any]]
    comment: str | None = Field(default=None, max_length=500)


@router.get("/admin", response_class=HTMLResponse)
def admin_page(request: Request, session: Session = Depends(staff_session),
               core: Core = Depends(get_core)):
    return request.app.state.templates.TemplateResponse(
        request=request, name="admin.html",
        context={"title": "Администрирование", "account": session.account,
                 "sources": core.admin.list_sources(),
                 "outbox": core.admin.list_outbox(50),
                 "policy": core.admin.active_policy()})


@router.get("/api/v1/rules")
def read_rules(session: Session = Depends(admin_session), core: Core = Depends(get_core)):
    policy = core.admin.active_policy()
    if policy is None:
        raise NotFound("Активная политика не задана")
    return _policy_view(policy)


@router.put("/api/v1/rules", status_code=201)
def update_rules(payload: PolicyIn, request: Request,
                 session: Session = Depends(admin_session),
                 core: Core = Depends(get_core)):
    require_origin(request, core.settings.app_origin)
    require_csrf(request, session, core.auth)
    version_id = core.admin.create_policy(
        phrases=payload.phrases, markers=payload.markers, n=payload.n,
        t_seconds=payload.t_seconds, predicate_specs=payload.predicate_specs,
        expected_version_id=payload.expected_version_id,
        author_id=session.account.user_id, comment=payload.comment)
    return {"version_id": str(version_id)}


@router.get("/api/v1/rules/versions")
def policy_versions(limit: int = Query(50, ge=1, le=200),
                    session: Session = Depends(admin_session),
                    core: Core = Depends(get_core)):
    items = core.admin.policy_versions(limit)
    return {"items": [dict(item) for item in items], "total": len(items)}


@router.get("/api/v1/rules/versions/{version_id}")
def policy_version(version_id: UUID, session: Session = Depends(admin_session),
                   core: Core = Depends(get_core)):
    policy = core.admin.policy_version(version_id)
    if policy is None:
        raise NotFound("Версия политики не найдена")
    return _policy_view(policy)


@router.get("/api/v1/sources")
def list_sources(session: Session = Depends(admin_session),
                 core: Core = Depends(get_core)):
    return {"items": core.admin.list_sources()}


@router.get("/api/v1/documents")
def list_documents(limit: int = Query(100, ge=1, le=500),
                   session: Session = Depends(admin_session),
                   core: Core = Depends(get_core)):
    """Метаданные документов без текстов (ТЗ §10)."""
    return {"items": core.admin.list_documents(limit)}


@router.get("/api/v1/knowledge/facts")
def list_facts(limit: int = Query(100, ge=1, le=500),
               session: Session = Depends(admin_session),
               core: Core = Depends(get_core)):
    return {"items": core.admin.list_facts(limit)}


def _policy_view(policy: dict[str, Any]) -> dict[str, Any]:
    return {"version_id": str(policy["version_id"]),
            "created_at": policy["created_at"],
            "created_by": str(policy["created_by"]) if policy["created_by"] else None,
            "phrases": list(policy["phrases"]),
            "markers": list(policy["output_markers"]),
            "n": policy["n"], "t_seconds": policy["t_seconds"],
            "predicate_specs": policy["predicate_specs"],
            "content_hash": policy["content_hash"],
            "active": policy.get("active", True)}
