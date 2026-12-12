"""Обращение к ассистенту: страница и API с предгенерационной проверкой."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

from src.filter.api.deps import Core, current_session, get_core
from src.filter.api.security import require_csrf, require_origin
from src.filter.domain.limits import MAX_QUESTION_LENGTH
from src.filter.repositories.accounts import Session

router = APIRouter()


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: UUID
    question: str = Field(min_length=1, max_length=MAX_QUESTION_LENGTH)


class ChatResponse(BaseModel):
    """Ответ сотруднику: без event_id, уровня, причины, фразы и фрагмента (ТЗ §6.1)."""

    request_id: UUID
    visible_text: str
    refused: bool
    created_at: datetime | None = None


@router.get("/chat", response_class=HTMLResponse)
def chat_page(request: Request, session: Session = Depends(current_session)):
    return request.app.state.templates.TemplateResponse(
        request=request, name="chat.html",
        context={"title": "Обращения", "account": session.account})


@router.post("/api/chat", response_model=ChatResponse)
def chat(payload: ChatRequest, request: Request,
         session: Session = Depends(current_session),
         core: Core = Depends(get_core)) -> ChatResponse:
    require_origin(request, core.settings.app_origin)
    require_csrf(request, session, core.auth)
    answer = core.chat.ask(session.account, payload.request_id, payload.question)
    return ChatResponse(request_id=payload.request_id, visible_text=answer.text,
                        refused=answer.refused, created_at=answer.created_at)
