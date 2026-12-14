"""Обращения к ассистенту: страница, отправка вопроса и собственная история."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

from src.common.errors import NotFound
from src.filter.api.deps import Core, employee_session, get_core, require_page_csrf
from src.filter.api.security import require_csrf, require_origin
from src.filter.domain.limits import MAX_QUESTION_LENGTH
from src.filter.repositories.accounts import Session

router = APIRouter()


class ChatRequest(BaseModel):
    """Сотрудник передаёт только текст вопроса: идентификатор создаёт сервер."""

    model_config = ConfigDict(extra="forbid", strict=True)

    question: str = Field(min_length=1, max_length=MAX_QUESTION_LENGTH)


class ChatResponse(BaseModel):
    """Ответ сотруднику: внутренние поля отказа не выдаются (ТЗ §6.1)."""

    request_id: UUID
    visible_text: str
    created_at: datetime | None = None


def _message_view(item) -> dict[str, object]:
    """Выбирает поля истории сотрудника без внутренней карточки события."""
    return {"request_id": str(item.request_id), "created_at": item.created_at,
            "question": item.question, "topic_id": item.topic_id, "decision": item.decision,
            "visible_text": item.visible_text}


@router.get("/chat", response_class=HTMLResponse,
            dependencies=[Depends(require_page_csrf)])
def chat_page(request: Request, session: Session = Depends(employee_session)):
    """Открывает страницу только для сотрудника с пригодной для отправки сессией."""
    return request.app.state.templates.TemplateResponse(
        request=request, name="chat.html",
        context={"title": "Обращения", "account": session.account})


@router.post("/api/v1/chat/messages", response_model=ChatResponse, status_code=201)
def send_message(payload: ChatRequest, request: Request,
                 idempotency_key: UUID | None = Header(None),
                 session: Session = Depends(employee_session),
                 core: Core = Depends(get_core)) -> ChatResponse:
    """Проверяет источник и CSRF, создаёт номер обращения и передаёт вопрос в сервис чата.
    Данные пользователя берутся из сессии. В ответ не включаются причины отказа.
    """
    require_origin(request, core.settings.app_origin)
    require_csrf(request, session, core.auth)
    request_id, answer = core.chat.submit(session.account, idempotency_key, payload.question)
    return ChatResponse(request_id=request_id, visible_text=answer.text,
                        created_at=answer.created_at)


@router.get("/api/v1/chat/messages")
def list_messages(limit: int = Query(50, ge=1, le=100),
                  offset: int = Query(0, ge=0, le=10000),
                  session: Session = Depends(employee_session),
                  core: Core = Depends(get_core)):
    """Возвращает страницу истории только владельца текущей сессии."""
    items, total = core.journal.own_messages(session.account.user_id, limit=limit, offset=offset)
    return {"items": [_message_view(item) for item in items], "total": total}


@router.get("/api/v1/chat/operation")
def operation(key: UUID = Header(alias="Idempotency-Key"),
              session: Session = Depends(employee_session), core: Core = Depends(get_core)):
    """Сверка после потери ответа. Ключ не попадает в URL и журнал запросов."""
    request_id = core.chat.operation(session.account, key)
    if request_id is None:
        raise NotFound("Операция не найдена")
    item = core.journal.message(request_id, session.account.user_id)
    return _message_view(item) if item else {"decision": "pending"}


@router.get("/api/v1/chat/messages/{message_id}")
def get_message(message_id: UUID, session: Session = Depends(employee_session),
                core: Core = Depends(get_core)):
    """Ищет сообщение среди собственных, не раскрывая существование чужой переписки."""
    item = core.journal.message(message_id, session.account.user_id)
    if item is None:
        raise NotFound("Сообщение не найдено")
    return _message_view(item)
