"""Сессии в cookie, CSRF и защитные заголовки.

Ограничение размера тела запроса вынесено в `src/common/middleware.py` и
используется обоими приложениями.
"""
from __future__ import annotations

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

from src.common.clock import utcnow
from src.common.errors import Forbidden, Unauthorized
from src.filter.repositories.accounts import Session
from src.filter.services.auth import AuthService, SessionBundle

SESSION_COOKIE = "sid"
CSRF_COOKIE = "csrf"
CSRF_HEADER = "X-CSRF-Token"
SESSION_COOKIE_PATH = "/"
SESSION_SAMESITE = "strict"


def set_session_cookies(response: Response, bundle: SessionBundle) -> None:
    """Обе cookie закрыты от JavaScript. Заголовок CSRF формируется через auth/me."""
    remaining = int((bundle.session.expires_at - utcnow()).total_seconds())
    response.set_cookie(SESSION_COOKIE, bundle.token, max_age=max(remaining, 1),
                        httponly=True, secure=True, samesite=SESSION_SAMESITE,
                        path=SESSION_COOKIE_PATH)
    # После перезапуска браузера sid и связанный с ним CSRF должны жить одинаково долго.
    response.set_cookie(CSRF_COOKIE, bundle.csrf_token, max_age=max(remaining, 1),
                        httponly=True, secure=True,
                        samesite=SESSION_SAMESITE, path=SESSION_COOKIE_PATH)


def clear_session_cookies(response: Response) -> None:
    """Удаление повторяет атрибуты установки, иначе браузер оставит cookie."""
    response.delete_cookie(SESSION_COOKIE, path=SESSION_COOKIE_PATH, secure=True,
                           httponly=True, samesite=SESSION_SAMESITE)
    response.delete_cookie(CSRF_COOKIE, path=SESSION_COOKIE_PATH, secure=True,
                           httponly=True, samesite=SESSION_SAMESITE)


def _token(request: Request, name: str) -> str | None:
    value = request.cookies.get(name)
    return value if value else None


def optional_session(request: Request, auth: AuthService) -> Session | None:
    """Разрешает отсутствие сессии на страницах входа и перенаправления."""
    return auth.authenticate(_token(request, SESSION_COOKIE))


def require_session(request: Request, auth: AuthService) -> Session:
    """Прерывает защищённый запрос при отсутствии действующей сессии."""
    session = optional_session(request, auth)
    if session is None:
        raise Unauthorized("Требуется вход")
    return session


def require_csrf(request: Request, session: Session, auth: AuthService) -> None:
    """Сверяет токен в заголовке с cookie и с хешем в сессии.
    Одних cookie, которые браузер прикладывает автоматически, недостаточно.
    """
    header = request.headers.get(CSRF_HEADER)
    cookie = _token(request, CSRF_COOKIE)
    if not header or not cookie or header != cookie:
        raise Forbidden("CSRF-токен не совпадает")
    if not auth.csrf_ok(session, header):
        raise Forbidden("CSRF-токен недействителен")


def require_origin(request: Request, allowed: str) -> None:
    """Изменяющий запрос обязан прийти с точным разрешённым `Origin`.

    Отсутствие заголовка и `Origin: null` отклоняются: иначе проверку можно обойти,
    отправив запрос без заголовка.
    """
    origin = request.headers.get("origin")
    if origin is None or origin == "null" or origin != allowed:
        raise Forbidden("Недопустимый источник запроса")


def verify_mutation(request: Request, session: Session, auth: AuthService,
                    allowed_origin: str) -> None:
    """Единая проверка изменяющего запроса из браузера: сначала Origin, затем CSRF."""
    require_origin(request, allowed_origin)
    require_csrf(request, session, auth)


def accepts_html(request: Request) -> bool:
    """`True`, если запрос прислан браузерной формой (`Accept: text/html`).

    От этого зависит форма тела ошибки: страница входа показывает сообщение в HTML,
    а API-клиент получает единый JSON-формат `{"error": {...}}` (README, ТЗ §11).
    """
    return "text/html" in request.headers.get("accept", "").lower()


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Задаёт браузерные ограничения для ответов приложения и правила кеширования."""
    async def dispatch(self, request: Request, call_next):
        """Добавляет защитные заголовки к сформированному ответу с учётом статических ресурсов."""
        response = await call_next(request)
        if request.url.scheme == "https":
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        response.headers.setdefault("Cache-Control", "no-store")
        if request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "public, max-age=3600"
        return response
