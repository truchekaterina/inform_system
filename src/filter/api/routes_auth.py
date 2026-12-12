"""Страницы входа и выхода."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from src.common.errors import AppError
from src.filter.api.deps import Core, get_core
from src.filter.api.security import (
    accepts_html,
    clear_session_cookies,
    optional_session,
    require_origin,
    set_session_cookies,
)

router = APIRouter()


@router.get("/", include_in_schema=False)
def index(request: Request, core: Core = Depends(get_core)):
    session = optional_session(request, core.auth)
    return RedirectResponse("/chat" if session else "/login", status_code=303)


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, core: Core = Depends(get_core),
               error: str | None = None):
    if optional_session(request, core.auth) is not None:
        return RedirectResponse("/chat", status_code=303)
    return request.app.state.templates.TemplateResponse(
        request=request, name="login.html",
        context={"title": "Вход", "error": error})


@router.post("/login")
def login(request: Request, login: str = Form(..., max_length=64),
          password: str = Form(..., max_length=256), core: Core = Depends(get_core)):
    require_origin(request, core.settings.app_origin)
    client = request.client.host if request.client else "-"
    try:
        bundle = core.auth.login(login, password, client)
    except AppError as exc:
        if not accepts_html(request):
            # API-клиент получает единый JSON-формат ошибки через обработчик AppError.
            raise
        return request.app.state.templates.TemplateResponse(
            request=request, name="login.html",
            context={"title": "Вход", "error": str(exc)}, status_code=exc.status_code)
    response = RedirectResponse("/chat", status_code=303)
    set_session_cookies(response, bundle)
    return response


@router.post("/logout")
def logout(request: Request, core: Core = Depends(get_core)):
    require_origin(request, core.settings.app_origin)
    core.auth.logout(request.cookies.get("sid"))
    response = RedirectResponse("/login", status_code=303)
    clear_session_cookies(response)
    return response
