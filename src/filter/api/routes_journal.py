"""Журнал обращений и событий ИБ: страницы и API раздела 11 ТЗ."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse

from src.common.clock import utcnow
from src.common.delivery import registry_available
from src.common.errors import NotFound
from src.filter.api.deps import Core, get_core, journal_session, monitoring_session
from src.filter.api.security import require_csrf, require_origin
from src.filter.repositories.accounts import Session
from src.filter.repositories.journal import EventFilters

router = APIRouter()


def _detail(core: Core, event_id: UUID) -> dict:
    detail = core.journal.event_detail(event_id)
    if detail is None:
        raise NotFound("Событие не найдено")
    return detail


@router.get("/journal", response_class=HTMLResponse)
def journal_page(request: Request, limit: int = Query(15, ge=1, le=100),
                 offset: int = Query(0, ge=0, le=1000000),
                 search: str = Query("", max_length=128),
                 level: str = Query("", max_length=8), state: str = Query("", max_length=16),
                 sort: Literal["new", "old"] = "new",
                 session: Session = Depends(journal_session),
                 core: Core = Depends(get_core)):
    items = core.journal.messages(limit)
    filters = EventFilters(search=search.strip(), level=level or None, state=state or None)
    events, total = core.journal.events(filters, limit, offset, oldest=sort == "old")
    return request.app.state.templates.TemplateResponse(
        request=request, name="journal.html",
        context={"title": "Журнал", "account": session.account, "items": items,
                 "events": events, "total": total, "offset": offset, "limit": limit,
                 "filters": filters, "sort": sort})


@router.get("/journal/{event_id}", response_class=HTMLResponse)
def event_page(event_id: UUID, request: Request,
               session: Session = Depends(journal_session),
               core: Core = Depends(get_core)):
    detail = _detail(core, event_id)
    return request.app.state.templates.TemplateResponse(
        request=request, name="event.html",
        context={"title": "Событие", "account": session.account, "event": detail,
                 "card": detail["card"], "calls": core.journal.calls(event_id, 100, 0),
                 "inspected": core.journal.last_inspection(event_id)})


@router.post("/api/v1/journal/{event_id}/inspect")
def inspect_delivery(event_id: UUID, request: Request,
                     session: Session = Depends(journal_session), core: Core = Depends(get_core)):
    core.require_roles(session, frozenset({"specialist"}))
    require_origin(request, core.settings.app_origin)
    require_csrf(request, session, core.auth)
    _detail(core, event_id)
    attempts = core.journal.calls(event_id, 100, 0)
    core.journal.record_inspection(event_id, session.account.user_id)
    return {"attempts": attempts}


def _filters(user_id: UUID | None = None, topic_id: str | None = Query(None, max_length=64),
             phrase: str | None = Query(None, max_length=256),
             reason_code: str | None = Query(None, max_length=64),
             level: str | None = None, state: str | None = None,
             date_from: datetime | None = None, date_to: datetime | None = None,
             before: datetime | None = None, hours: int | None = Query(None, ge=1, le=720)):
    if hours and date_from is None:
        date_from = utcnow() - timedelta(hours=hours)
    return EventFilters(user_id=user_id, topic_id=topic_id, phrase=phrase, reason_code=reason_code,
                        level=level, state=state, date_from=date_from, date_to=date_to, before=before)


@router.get("/api/v1/journal/summary")
def summary_api(filters: EventFilters = Depends(_filters),
                session: Session = Depends(journal_session), core: Core = Depends(get_core)):
    return core.journal.summary(filters)


@router.get("/api/v1/journal")
def journal_api(limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0, le=10000),
                filters: EventFilters = Depends(_filters),
                session: Session = Depends(journal_session), core: Core = Depends(get_core)):
    items, total = core.journal.events(filters, limit, offset)
    return {"items": items, "total": total, "registry_available": _registry_ready(core)}


def _registry_ready(core: Core) -> bool:
    return asyncio.run(registry_available(core.settings.registry_url, core.settings.ca_file))


@router.get("/api/v1/calls")
def calls_api(event_id: UUID, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0, le=10000),
              session: Session = Depends(journal_session), core: Core = Depends(get_core)):
    return {"attempts": core.journal.calls(event_id, limit, offset)}


@router.get("/api/v1/journal/{event_id}")
def event_api(event_id: UUID, session: Session = Depends(journal_session),
              core: Core = Depends(get_core)):
    detail = _detail(core, event_id)
    return {"event_id": str(detail["event_id"]), "card": detail["card"],
            "delivery_state": detail["delivery_state"], "attempts": detail["attempts"]}


@router.get("/api/v1/journal/{event_id}/phrases")
def phrases_api(event_id: UUID, session: Session = Depends(journal_session),
                core: Core = Depends(get_core)):
    card = _detail(core, event_id)["card"]
    return {"prior_events": card["prior_events"],
            "prior_truncated": card["prior_truncated"]}


@router.get("/api/v1/journal/{event_id}/delivery")
def delivery_api(event_id: UUID, session: Session = Depends(journal_session),
                 core: Core = Depends(get_core)):
    detail = _detail(core, event_id)
    return {"state": detail["delivery_state"], "attempt_count": detail["attempt_count"],
            "delivered_at": detail["delivered_at"], "last_error": detail["last_error"],
            "attempts": detail["attempts"]}


@router.get("/api/v1/monitoring/status")
def monitoring_status(hours: int = Query(24, ge=1, le=720),
                      session: Session = Depends(monitoring_session),
                      core: Core = Depends(get_core)):
    """Обезличенное состояние стенда для проверяющего и администратора."""
    summary = core.journal.monitoring(utcnow() - timedelta(hours=hours))
    return {**core.admin.delivery_health(), "queue": core.admin.outbox_counts(), "since": summary["since"], "messages": summary["messages"],
            "counts_by_reason": summary["events"],
            "registry_available": _registry_ready(core)}
