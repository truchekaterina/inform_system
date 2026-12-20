"""Вход через HTML и JSON, проверка текущей сессии и выход.
Оба варианта входа используют AuthService и общие правила установки cookie.
"""
from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, Form, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from src.common.errors import AppError, Forbidden
from src.filter.api.deps import Core, current_session, get_core
from src.filter.api.security import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    accepts_html,
    clear_session_cookies,
    optional_session,
    require_origin,
    set_session_cookies,
    verify_mutation,
)
from src.filter.repositories.accounts import Session

router = APIRouter()


def _home(role: str) -> str:
    """Выбирает стартовую страницу по роли. Каждый маршрут отдельно проверяет доступ."""
    return {"employee": "/chat",
            "specialist": "/journal"}[role]


@router.get("/", include_in_schema=False)
def index(request: Request, core: Core = Depends(get_core)):
    """Направляет гостя на вход, а пользователя с сессией в его раздел."""
    session = optional_session(request, core.auth)
    return RedirectResponse(_home(session.account.role) if session else "/login", status_code=303)


def _login_form(request: Request, error: str | None, status: int = 200):
    token = secrets.token_urlsafe(32)
    response = request.app.state.templates.TemplateResponse(
        request=request, name="login.html", status_code=status,
        context={"title": "Вход", "error": error, "login_token": token})
    response.set_cookie("__Host-login", token, max_age=900, path="/", secure=True,
                        httponly=True, samesite="strict")
    return response


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, core: Core = Depends(get_core),
               error: str | None = None):
    """Разрешает повторный вход при потере CSRF-cookie даже с действующей сессией."""
    session = optional_session(request, core.auth)
    if session and core.auth.csrf_ok(session, request.cookies.get(CSRF_COOKIE)):
        return RedirectResponse(_home(session.account.role), status_code=303)
    if session:
        error = "Для продолжения работы войдите повторно."
    return _login_form(request, error)


@router.post("/login")
def login(request: Request, csrf_token: str = Form("", max_length=64),
          login: str = Form(..., max_length=64),
          password: str = Form(..., max_length=256), core: Core = Depends(get_core)):
    """Обрабатывает HTML-форму и при успехе устанавливает cookie перед перенаправлением."""
    try:
        expected = request.cookies.get("__Host-login", "")
        if not expected or not secrets.compare_digest(expected.encode(), csrf_token.encode()):
            raise Forbidden("Форма устарела. Повторите вход.")
        bundle = _login(request, core, login, password)
    except AppError as exc:
        if not accepts_html(request):
            # API-клиент получает единый JSON-формат ошибки через обработчик AppError.
            raise
        return _login_form(request, str(exc), exc.status_code)
    response = RedirectResponse(_home(bundle.session.account.role), status_code=303)
    response.delete_cookie("__Host-login", secure=True, httponly=True, samesite="strict")
    set_session_cookies(response, bundle)
    return response


class LoginBody(BaseModel):
    """Данные входа через JSON. Роль определяется по учётной записи."""
    model_config = ConfigDict(extra="forbid")
    login: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


def _login(request: Request, core: Core, login: str, password: str):
    """Проверяет источник запроса и передаёт данные входа с адресом клиента ограничителю."""
    require_origin(request, core.settings.app_origin)
    client = request.client.host if request.client else "-"
    return core.auth.login(login, password, client)


def _user(session: Session) -> dict:
    account = session.account
    return {"user_id": account.user_id, "login": account.login, "role": account.role}


@router.post("/api/v1/auth/login")
def login_api(request: Request, body: LoginBody, response: Response, core: Core = Depends(get_core)):
    """Создаёт сессию через общий сценарий входа и возвращает данные для следующих запросов."""
    bundle = _login(request, core, body.login, body.password)
    set_session_cookies(response, bundle)
    return {"user": _user(bundle.session), "csrf_token": bundle.csrf_token}


@router.get("/api/v1/auth/me")
def me_api(request: Request, session: Session = Depends(current_session),
           core: Core = Depends(get_core)):
    """Подтверждает принадлежность CSRF-токена действующей сессии."""
    token = request.cookies.get(CSRF_COOKIE)
    if not core.auth.csrf_ok(session, token):
        raise Forbidden("CSRF-токен недействителен")
    return {**_user(session), "csrf_token": token}


@router.post("/api/v1/auth/logout", status_code=204)
def logout_api(request: Request, session: Session = Depends(current_session),
               core: Core = Depends(get_core)):
    """После проверок запроса отзывает сессию на сервере и удаляет cookie."""
    verify_mutation(request, session, core.auth, core.settings.app_origin)
    core.auth.logout(request.cookies.get(SESSION_COOKIE))
    response = Response(status_code=204)
    clear_session_cookies(response)
    return response
