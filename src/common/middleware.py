"""Общие ASGI-middleware: метка запроса и ограничение размера тела.

Одна реализация используется и Filter, и Registry — различается только лимит,
который задаётся при подключении middleware.
"""
from __future__ import annotations

from uuid import uuid4

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.common.errors import error_body


def trace_id(request: Request) -> str:
    """Метка запроса для журналов и тела ошибки."""
    return getattr(request.state, "trace_id", None) or uuid4().hex



class BodyLimitMiddleware:
    """Ограничивает тело запроса до разбора обработчиком.

    Сначала проверяется объявленный `Content-Length` (некорректное или отрицательное
    значение отклоняется), затем фактически прочитанные байты ASGI-тела. Тело в пределах
    лимита буферизуется и воспроизводится обработчику через `receive`.
    """

    def __init__(self, app: ASGIApp, limit: int, post_limits: dict[str, int] | None = None) -> None:
        if limit < 1:
            raise ValueError("invalid_limit")
        self.app = app
        self.limit = limit
        self.post_limits = post_limits or {}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Ограничивает размер входящего тела, в том числе когда клиент не указал длину."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        trace_id = uuid4().hex
        scope.setdefault("state", {})["trace_id"] = trace_id

        limit = self.post_limits.get(scope["path"], self.limit) if scope.get("method") == "POST" else self.limit
        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared is not None:
            try:
                length = int(declared)
            except ValueError:
                length = -1
            if length < 0:
                await self._reject(scope, receive, send, 400, "invalid_content_length",
                                   "Некорректный размер запроса", trace_id)
                return
            if length > limit:
                await self._reject(scope, receive, send, 413, "payload_too_large",
                                   "Размер запроса превышен", trace_id)
                return

        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            if message["type"] != "http.request":
                continue
            body.extend(message.get("body", b""))
            if len(body) > limit:
                await self._reject(scope, receive, send, 413, "payload_too_large",
                                   "Размер запроса превышен", trace_id)
                return
            if not message.get("more_body", False):
                break

        replayed = False

        async def replay() -> Message:
            """Передаёт проверенное тело следующему обработчику один раз."""
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        await self.app(scope, replay, send)

    @staticmethod
    async def _reject(scope: Scope, receive: Receive, send: Send, status: int, code: str,
                      message: str, trace_id: str) -> None:
        """Завершает запрос до передачи слишком большого тела обработчику."""
        response = JSONResponse(error_body(code, message, trace_id), status_code=status)
        await response(scope, receive, send)
