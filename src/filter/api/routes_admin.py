"""Администрирование: политика (rules), источники, документы, факты, очередь."""
from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

from src.common.errors import NotFound
from src.filter.api.deps import Core, admin_session, get_core
from src.filter.api.routes_health import _ready
from src.filter.api.routes_journal import _registry_ready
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
def admin_page(request: Request, section: Literal["overview", "knowledge", "sources", "policy", "delivery"] = "overview",
               session: Session = Depends(admin_session),
               core: Core = Depends(get_core)):
    context = {"title": "Администрирование", "account": session.account, "section": section}
    if section in ("overview", "knowledge", "sources"):
        context.update(core.admin.catalog())
    if section in ("overview", "delivery"):
        context["ready"] = _ready(core)
        context["registry"] = _registry_ready(core)
        context["outbox"] = core.admin.outbox_counts()
        context.update(core.admin.delivery_health())
    if section == "policy":
        context["versions"], context["total"] = core.admin.policy_versions(100)
    if section in ("overview", "policy"):
        context["policy"] = core.admin.active_policy()
    return request.app.state.templates.TemplateResponse(
        request=request, name="admin.html", context=context)


@router.get("/admin/documents/{version}", response_class=HTMLResponse)
def document_page(version: UUID, request: Request, session: Session = Depends(admin_session),
                  core: Core = Depends(get_core)):
    rows = core.admin.catalog()["documents"]
    doc = next((r for r in rows if r["document_version_id"] == version), None)
    if not doc:
        raise NotFound("Версия документа не найдена")
    history = [r for r in rows if r["source_id"] == doc["source_id"]
               and r["document_id"] == doc["document_id"]]
    return request.app.state.templates.TemplateResponse(
        request=request, name="admin.html",
        context={"title": doc["title"], "account": session.account, "section": "knowledge",
                 "doc": doc, "history": sorted(history, key=lambda r: r["registered_at"], reverse=True)})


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
    items, total = core.admin.policy_versions(limit)
    return {"items": items, "total": total}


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
