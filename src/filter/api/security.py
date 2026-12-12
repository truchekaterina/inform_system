"""Сессии в cookie, CSRF, размер тела и защитные заголовки."""
from __future__ import annotations

from datetime import UTC

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from src.common.errors import Forbidden, Unauthorized
from src.filter.repositories.accounts import Session
from src.filter.services.auth import AuthService, SessionBundle

SESSION_COOKIE = "sid"
CSRF_COOKIE = "csrf"
CSRF_HEADER = "X-CSRF-Token"
MAX_BODY_BYTES = 262144
SESSION_COOKIE_PATH = "/"


def set_session_cookies(response: Response, bundle: SessionBundle) -> None:
    from datetime import datetime

    remaining = int((bundle.session.expires_at - datetime.now(UTC)).total_seconds())
    response.set_cookie(SESSION_COOKIE, bundle.token, max_age=max(remaining, 1),
                        httponly=True, secure=True, samesite="lax", path=SESSION_COOKIE_PATH)
    response.set_cookie(CSRF_COOKIE, bundle.csrf_token, httponly=False, secure=True,
                        samesite="lax", path=SESSION_COOKIE_PATH)


def clear_session_cookies(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path=SESSION_COOKIE_PATH)
    response.delete_cookie(CSRF_COOKIE, path=SESSION_COOKIE_PATH)


def _token(request: Request, name: str) -> str | None:
    value = request.cookies.get(name)
    return value if value else None


def optional_session(request: Request, auth: AuthService) -> Session | None:
    return auth.authenticate(_token(request, SESSION_COOKIE))


def require_session(request: Request, auth: AuthService) -> Session:
    session = optional_session(request, auth)
    if session is None:
        raise Unauthorized("Требуется вход")
    return session


def require_csrf(request: Request, session: Session, auth: AuthService) -> None:
    header = request.headers.get(CSRF_HEADER)
    cookie = _token(request, CSRF_COOKIE)
    if not header or not cookie or header != cookie:
        raise Forbidden("CSRF-токен не совпадает")
    if not auth.csrf_ok(session, header):
        raise Forbidden("CSRF-токен недействителен")


def require_origin(request: Request, allowed: str) -> None:
    origin = request.headers.get("origin")
    if origin and origin.rstrip("/") != allowed.rstrip("/"):
        raise Forbidden("Недопустимый источник запроса")


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        response.headers.setdefault("Cache-Control", "no-store")
        if request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "public, max-age=3600"
        return response


class BodyLimitMiddleware:
    """Отклоняет запросы с телом больше лимита до чтения формы."""

    def __init__(self, app, limit: int = MAX_BODY_BYTES) -> None:
        self.app = app
        self.limit = limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    length = int(value)
                except ValueError:
                    length = 0
                if length > self.limit:
                    response = JSONResponse(
                        {"error": "payload_too_large", "message": "Размер запроса превышен"},
                        status_code=413)
                    await response(scope, receive, send)
                    return
        await self.app(scope, receive, send)
