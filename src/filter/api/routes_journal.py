"""Журнал событий, карточки и попытки доставки для специалиста.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

from src.common.clock import utcnow
from src.common.errors import NotFound
from src.filter.api.deps import (
    Core,
    get_core,
    journal_session,
    require_page_csrf,
)
from src.filter.api.security import verify_mutation
from src.filter.repositories.accounts import Session
from src.filter.repositories.journal import EventFilters
from src.filter.services.monitoring import filter_ready, registry_ready

router = APIRouter()


def _detail(core: Core, event_id: UUID) -> dict:
    """Преобразует отсутствие события в единый ответ для страницы и API."""
    detail = core.journal.event_detail(event_id)
    if detail is None:
        raise NotFound("Событие не найдено")
    return detail


@router.get("/journal", response_class=HTMLResponse,
            dependencies=[Depends(require_page_csrf)])
def journal_page(request: Request, limit: int = Query(15, ge=1, le=100),
                 offset: int = Query(0, ge=0, le=1000000),
                 search: str = Query("", max_length=128),
                 level: str = Query("", max_length=8), state: str = Query("", max_length=16),
                 review: Literal["", "new", "working", "closed", "not_required"] = "",
                 sort: Literal["new", "old"] = "new",
                 session: Session = Depends(journal_session),
                 core: Core = Depends(get_core)):
    """Загружает события с фильтрами и сортировкой."""
    filters = EventFilters(search=search.strip(), level=level or None, state=state or None,
                           review=review or None)
    events, total = core.journal.events(filters, limit, offset, oldest=sort == "old")
    return request.app.state.templates.TemplateResponse(
        request=request, name="journal.html",
        context={"title": "Инциденты", "account": session.account,
                 "events": events, "total": total, "offset": offset, "limit": limit,
                 "counts": core.journal.summary(filters), "filters": filters, "sort": sort})


@router.get("/journal/{event_id}", response_class=HTMLResponse,
            dependencies=[Depends(require_page_csrf)])
def event_page(event_id: UUID, request: Request,
               session: Session = Depends(journal_session),
               core: Core = Depends(get_core)):
    """Собирает для специалиста карточку, попытки и сведения об осмотре."""
    detail = _detail(core, event_id)
    return request.app.state.templates.TemplateResponse(
        request=request, name="event.html",
        context={"title": "Событие", "account": session.account, "event": detail,
                 "card": detail["card"], "calls": core.journal.calls(event_id, 100, 0),
                 "history": core.journal.event_history(event_id),
                 "inspected": core.journal.last_inspection(event_id)})


@router.post("/api/v1/journal/{event_id}/inspect")
def inspect_delivery(event_id: UUID, request: Request,
                     session: Session = Depends(journal_session), core: Core = Depends(get_core)):
    """Фиксирует осмотр только от имени специалиста. Обычное чтение карточки аудит не создаёт."""
    verify_mutation(request, session, core.auth, core.settings.app_origin)
    _detail(core, event_id)
    attempts = core.journal.calls(event_id, 100, 0)
    core.journal.record_inspection(event_id, session.account.user_id)
    return {"attempts": attempts}


class StartReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["start"]


class CloseReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["close"]
    result: Literal["confirmed", "dismissed", "inconclusive"]
    comment: str = Field(min_length=1, max_length=500)


@router.post("/api/v1/journal/{event_id}/review")
def review_event(event_id: UUID, request: Request, payload: StartReview | CloseReview,
                 session: Session = Depends(journal_session), core: Core = Depends(get_core)):
    verify_mutation(request, session, core.auth, core.settings.app_origin)
    if isinstance(payload, CloseReview):
        core.journal.review(event_id, session.account.user_id, result=payload.result,
                            comment=payload.comment)
    else:
        core.journal.review(event_id, session.account.user_id)
    return {"status": "ok"}


def _filters(user_id: UUID | None = None, topic_id: str | None = Query(None, max_length=64),
             phrase: str | None = Query(None, max_length=256),
             reason_code: str | None = Query(None, max_length=64),
             level: str | None = None, state: str | None = None,
             review: Literal["new", "working", "closed", "not_required"] | None = None,
             date_from: datetime | None = None, date_to: datetime | None = None,
             before: datetime | None = None, hours: int | None = Query(None, ge=1, le=720)):
    """Связывает параметры запроса с условиями отбора событий в репозитории."""
    if hours and date_from is None:
        date_from = utcnow() - timedelta(hours=hours)
    return EventFilters(user_id=user_id, topic_id=topic_id, phrase=phrase, reason_code=reason_code,
                        level=level, state=state, review=review, date_from=date_from, date_to=date_to, before=before)


@router.get("/api/v1/journal/summary")
def summary_api(filters: EventFilters = Depends(_filters),
                session: Session = Depends(journal_session), core: Core = Depends(get_core)):
    """Рассчитывает сводку по выбранным событиям журнала."""
    return core.journal.summary(filters)


@router.get("/api/v1/journal")
def journal_api(limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0, le=10000),
                filters: EventFilters = Depends(_filters),
                session: Session = Depends(journal_session), core: Core = Depends(get_core)):
    """Возвращает страницу журнала и отдельно проверяет текущую доступность реестра."""
    items, total = core.journal.events(filters, limit, offset)
    return {"items": items, "total": total, "registry_available": registry_ready(core.settings)}


@router.get("/api/v1/calls")
def calls_api(event_id: UUID, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0, le=10000),
              session: Session = Depends(journal_session), core: Core = Depends(get_core)):
    """Показывает историю вызовов для выбранного события."""
    return {"attempts": core.journal.calls(event_id, limit, offset)}


@router.get("/api/v1/journal/{event_id}")
def event_api(event_id: UUID, session: Session = Depends(journal_session),
              core: Core = Depends(get_core)):
    """Предоставляет сведения одного события пользователю с правом чтения журнала."""
    detail = _detail(core, event_id)
    review = {key: detail[key] for key in ("review_status", "responsible", "started_at",
                                         "closed_at", "result", "comment")}
    return {"event_id": str(detail["event_id"]), "card": detail["card"], "review": review,
            "delivery_state": detail["delivery_state"], "attempts": detail["attempts"]}


@router.get("/api/v1/journal/{event_id}/phrases")
def phrases_api(event_id: UUID, session: Session = Depends(journal_session),
                core: Core = Depends(get_core)):
    """Возвращает предысторию серии и признак её усечения из сохранённой карточки."""
    card = _detail(core, event_id)["card"]
    return {"prior_events": card["prior_events"],
            "prior_truncated": card["prior_truncated"]}


@router.get("/api/v1/journal/{event_id}/delivery")
def delivery_api(event_id: UUID, session: Session = Depends(journal_session),
                 core: Core = Depends(get_core)):
    """Возвращает состояние доставки события без запуска повторной отправки."""
    detail = _detail(core, event_id)
    return {"state": detail["delivery_state"], "attempt_count": detail["attempt_count"],
            "delivered_at": detail["delivered_at"], "last_error": detail["last_error"],
            "attempts": detail["attempts"]}


@router.get("/requests", response_class=HTMLResponse, dependencies=[Depends(require_page_csrf)])
def requests_page(request: Request, offset: int = Query(0, ge=0, le=1000000),
                  session: Session = Depends(journal_session), core: Core = Depends(get_core)):
    limit = 25
    items = core.journal.messages(limit + 1, offset)
    return request.app.state.templates.TemplateResponse(
        request=request, name="requests.html",
        context={"title": "Обращения", "account": session.account, "items": items[:limit],
                 "offset": offset, "limit": limit, "has_more": len(items) > limit})


@router.get("/monitor", response_class=HTMLResponse, dependencies=[Depends(require_page_csrf)])
def monitor_page(request: Request, session: Session = Depends(journal_session),
                 core: Core = Depends(get_core)):
    """Показывает готовность поиска и состояние доставки специалисту ИБ."""
    now = utcnow()
    activity = core.journal.activity(now)
    counts = core.journal.summary(EventFilters(date_from=now - timedelta(days=1), before=now))
    pending, total = core.journal.events(EventFilters(review="new"), 4, 0)
    return request.app.state.templates.TemplateResponse(
        request=request, name="monitor.html",
        context={"title": "Мониторинг", "account": session.account,
                 "activity": activity, "levels": counts["counts_by_level"],
                 "reasons": sorted(counts["counts_by_reason"].items(), key=lambda pair: -pair[1])[:4],
                 "pending": pending, "total": total,
                 "ready": filter_ready(core.settings, core.filter_db),
                 "registry": registry_ready(core.settings),
                 "outbox": core.delivery.outbox_counts(), **core.delivery.delivery_health()})


@router.get("/api/v1/monitoring/status")
def monitoring_status(hours: int = Query(24, ge=1, le=720),
                      session: Session = Depends(journal_session),
                      core: Core = Depends(get_core)):
    """Обезличенное состояние стенда для специалиста ИБ."""
    summary = core.journal.monitoring(utcnow() - timedelta(hours=hours))
    return {**core.delivery.delivery_health(), "queue": core.delivery.outbox_counts(), "since": summary["since"], "messages": summary["messages"],
            "counts_by_reason": summary["events"],
            "registry_available": registry_ready(core.settings)}
