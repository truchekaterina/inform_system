"""Администрирование: политика, источники, доставка."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

from src.filter.api.deps import Core, admin_session, current_session, get_core, staff_session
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
from src.filter.services.auth import hash_password

router = APIRouter()


class PolicyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phrases: list[str] = Field(min_length=1, max_length=MAX_PHRASES)
    markers: list[str] = Field(min_length=1, max_length=MAX_MARKERS)
    n: int = Field(ge=MIN_SERIES_N, le=MAX_SERIES_N)
    t_seconds: int = Field(ge=MIN_SERIES_T, le=MAX_SERIES_T)
    predicate_specs: dict[str, dict[str, Any]]
    comment: str | None = Field(default=None, max_length=500)


class SourceStateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    active: bool


class UserIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    login: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{2,63}$")
    password: str = Field(min_length=12, max_length=256)
    role: Literal["employee", "specialist", "auditor", "admin"]


@router.get("/admin", response_class=HTMLResponse)
def admin_page(request: Request, session: Session = Depends(staff_session),
               core: Core = Depends(get_core)):
    return request.app.state.templates.TemplateResponse(
        request=request, name="admin.html",
        context={"title": "Администрирование", "account": session.account,
                 "sources": core.admin.list_sources(),
                 "outbox": core.admin.list_outbox(50)})


@router.post("/api/admin/policy")
def create_policy(payload: PolicyIn, request: Request,
                  session: Session = Depends(admin_session),
                  core: Core = Depends(get_core)):
    require_origin(request, core.settings.app_origin)
    require_csrf(request, session, core.auth)
    version_id = core.admin.create_policy(
        phrases=payload.phrases, markers=payload.markers, n=payload.n,
        t_seconds=payload.t_seconds, predicate_specs=payload.predicate_specs,
        author_id=session.account.user_id, comment=payload.comment)
    return {"version_id": str(version_id)}


@router.post("/api/admin/sources/{source_id}/state")
def set_source_state(source_id: str, payload: SourceStateIn, request: Request,
                     session: Session = Depends(admin_session),
                     core: Core = Depends(get_core)):
    require_origin(request, core.settings.app_origin)
    require_csrf(request, session, core.auth)
    core.admin.set_source_active(source_id, payload.active, session.account.user_id)
    return {"source_id": source_id, "active": payload.active}


@router.post("/api/admin/users")
def create_user(payload: UserIn, request: Request,
                session: Session = Depends(admin_session),
                core: Core = Depends(get_core)):
    require_origin(request, core.settings.app_origin)
    require_csrf(request, session, core.auth)
    password_hash = hash_password(payload.password)
    account = core.accounts.create(payload.login, payload.role, password_hash)
    return {"user_id": str(account.user_id), "login": account.login, "role": account.role}


@router.get("/api/admin/sources")
def list_sources(session: Session = Depends(current_session),
                 core: Core = Depends(get_core)):
    core.require_roles(session, frozenset({"auditor", "admin"}))
    return {"items": core.admin.list_sources()}


@router.get("/api/admin/outbox")
def list_outbox(session: Session = Depends(staff_session),
                core: Core = Depends(get_core)):
    return {"items": core.admin.list_outbox(100)}
