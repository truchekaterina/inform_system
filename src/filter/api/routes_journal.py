"""Журнал обращений и событий ИБ."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse

from src.common.errors import NotFound
from src.filter.api.deps import STAFF_ROLES, Core, current_session, get_core
from src.filter.repositories.accounts import Session


router = APIRouter()


@router.get("/journal", response_class=HTMLResponse)
def journal_page(request: Request, limit: int = Query(50, ge=1, le=100),
                 session: Session = Depends(current_session),
                 core: Core = Depends(get_core)):
    staff = session.account.role in STAFF_ROLES
    items = core.journal.messages(session.account.user_id, limit=limit, all_users=staff)
    events = core.journal.events(limit=limit,
                                 user_id=None if staff else session.account.user_id)
    return request.app.state.templates.TemplateResponse(
        request=request, name="journal.html",
        context={"title": "Журнал", "account": session.account, "items": items,
                 "events": events, "staff": staff})


@router.get("/journal/{event_id}", response_class=HTMLResponse)
def event_page(event_id: UUID, request: Request,
               session: Session = Depends(current_session),
               core: Core = Depends(get_core)):
    detail = core.journal.event_detail(event_id)
    if detail is None:
        raise NotFound("Событие не найдено")
    if detail["user_id"] != session.account.user_id:
        core.require_roles(session, STAFF_ROLES)
    return request.app.state.templates.TemplateResponse(
        request=request, name="event.html",
        context={"title": "Событие", "account": session.account, "event": detail,
                 "card": detail["card"]})


@router.get("/api/events")
def events_api(limit: int = Query(50, ge=1, le=100), before: datetime | None = None,
               reason_code: str | None = Query(None, max_length=64),
               session: Session = Depends(current_session),
               core: Core = Depends(get_core)):
    staff = session.account.role in STAFF_ROLES
    items = core.journal.events(limit=limit, before=before, reason_code=reason_code,
                                user_id=None if staff else session.account.user_id)
    return {"items": [item.__dict__ for item in items]}


@router.get("/api/events/{event_id}")
def event_api(event_id: UUID, session: Session = Depends(current_session),
              core: Core = Depends(get_core)):
    detail = core.journal.event_detail(event_id)
    if detail is None:
        raise NotFound("Событие не найдено")
    if detail["user_id"] != session.account.user_id:
        core.require_roles(session, STAFF_ROLES)
    return {"event_id": str(detail["event_id"]), "card": detail["card"],
            "delivery_state": detail["delivery_state"], "attempts": detail["attempts"]}


@router.get("/api/journal/summary")
def summary_api(hours: int = Query(24, ge=1, le=720),
                session: Session = Depends(current_session),
                core: Core = Depends(get_core)):
    core.require_roles(session, STAFF_ROLES)
    from datetime import timedelta, timezone
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    return core.journal.summary(since)
