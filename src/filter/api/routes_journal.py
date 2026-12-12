"""Журнал обращений и событий ИБ: страницы и API раздела 11 ТЗ."""
from __future__ import annotations

from datetime import datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse

from src.common.clock import utcnow
from src.common.errors import NotFound
from src.filter.api.deps import STAFF_ROLES, Core, current_session, get_core
from src.filter.repositories.accounts import Session

router = APIRouter()


def _staff_detail(core: Core, session: Session, event_id: UUID) -> dict:
    """Карточка события: своя — сотруднику, чужая — только проверяющему."""
    detail = core.journal.event_detail(event_id)
    if detail is None:
        raise NotFound("Событие не найдено")
    if detail["user_id"] != session.account.user_id:
        core.require_roles(session, STAFF_ROLES)
    return detail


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
    detail = _staff_detail(core, session, event_id)
    return request.app.state.templates.TemplateResponse(
        request=request, name="event.html",
        context={"title": "Событие", "account": session.account, "event": detail,
                 "card": detail["card"]})


@router.get("/api/v1/journal/summary")
def summary_api(hours: int = Query(24, ge=1, le=720),
                session: Session = Depends(current_session),
                core: Core = Depends(get_core)):
    core.require_roles(session, STAFF_ROLES)
    return core.journal.summary(utcnow() - timedelta(hours=hours))


@router.get("/api/v1/journal")
def journal_api(limit: int = Query(50, ge=1, le=100), before: datetime | None = None,
                reason_code: str | None = Query(None, max_length=64),
                user_id: UUID | None = None,
                session: Session = Depends(current_session),
                core: Core = Depends(get_core)):
    staff = session.account.role in STAFF_ROLES
    if user_id is not None and not staff:
        core.require_roles(session, STAFF_ROLES)
    items = core.journal.events(limit=limit, before=before, reason_code=reason_code,
                                user_id=user_id if staff else session.account.user_id)
    # Локальный статус доставки авторитетен: недоступность Registry его не сбрасывает.
    return {"items": [item.__dict__ for item in items], "total": len(items),
            "registry_available": core.settings.registry_url is not None}


@router.get("/api/v1/journal/{event_id}")
def event_api(event_id: UUID, session: Session = Depends(current_session),
              core: Core = Depends(get_core)):
    detail = _staff_detail(core, session, event_id)
    return {"event_id": str(detail["event_id"]), "card": detail["card"],
            "delivery_state": detail["delivery_state"], "attempts": detail["attempts"]}


@router.get("/api/v1/journal/{event_id}/phrases")
def phrases_api(event_id: UUID, session: Session = Depends(current_session),
                core: Core = Depends(get_core)):
    card = _staff_detail(core, session, event_id)["card"]
    return {"prior_events": card["prior_events"],
            "prior_truncated": card["prior_truncated"]}


@router.get("/api/v1/journal/{event_id}/delivery")
def delivery_api(event_id: UUID, session: Session = Depends(current_session),
                 core: Core = Depends(get_core)):
    detail = _staff_detail(core, session, event_id)
    return {"state": detail["delivery_state"], "attempt_count": detail["attempt_count"],
            "delivered_at": detail["delivered_at"], "last_error": detail["last_error"],
            "attempts": detail["attempts"]}


@router.get("/api/v1/monitoring/status")
def monitoring_status(hours: int = Query(24, ge=1, le=720),
                      session: Session = Depends(current_session),
                      core: Core = Depends(get_core)):
    """Обезличенное состояние стенда для проверяющего и администратора."""
    core.require_roles(session, STAFF_ROLES)
    summary = core.journal.summary(utcnow() - timedelta(hours=hours))
    return {"since": summary["since"], "messages": summary["messages"],
            "counts_by_reason": summary["events"],
            "registry_available": core.settings.registry_url is not None}
