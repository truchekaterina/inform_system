"""Точка входа Filter. Связывает маршруты FastAPI, шаблоны, защиту HTTP и сервисы.
При запуске открывает пул filter_db и закрывает прерванные обращения до приёма новых.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from src.common.config import Settings
from src.common.db import Database
from src.common.errors import AppError, error_body
from src.common.logging import configure, get_logger
from src.common.middleware import BodyLimitMiddleware, trace_id
from src.filter.api.deps import build_core
from src.filter.api.routes_admin import router as admin_router
from src.filter.api.routes_auth import router as auth_router
from src.filter.api.routes_chat import router as chat_router
from src.filter.api.routes_health import router as health_router
from src.filter.api.routes_journal import router as journal_router
from src.filter.api.security import SecurityHeadersMiddleware
from src.filter.domain.limits import MAX_UPLOAD
from src.filter.domain.replies import DEFAULT_VISIBLE, NO_CONTEXT, TECHNICAL

BASE_DIR = Path(__file__).resolve().parents[3]
MAX_API_BODY_BYTES = 256 * 1024
log = get_logger(__name__)


def asset_url(name: str) -> str:
    """Ссылка на файл из ui/static с версией по времени изменения для кеша браузера."""
    path = BASE_DIR / "ui" / "static" / name
    try:
        version = int(path.stat().st_mtime)
    except OSError:
        version = 0
    return f"/static/{name}?v={version}"


def create_app(settings: Settings | None = None) -> FastAPI:
    """Создаёт приложение с заданными настройками или конфигурацией окружения."""
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        """Ограничивает время жизни соединений и сервисов временем работы приложения."""
        configure()
        db = Database(settings.require_filter_db(), name="filter")
        db.open()
        app.state.core = build_core(settings, db)
        # Восстановление до приёма запросов: прерванные сообщения закрываются событием.
        recovered = app.state.core.chat.recover_interrupted()
        if recovered:
            log.warning("interrupted_messages_recovered count=%s", recovered)
        log.info("filter_started env=%s", settings.app_env)
        try:
            yield
        finally:
            db.close()
            log.info("filter_stopped")

    app = FastAPI(title="Filter", version="5.0.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    templates = Jinja2Templates(directory=str(BASE_DIR / "ui" / "templates"))
    # Шаблоны получают версии статических файлов и единый источник текстов отказа.
    templates.env.globals["asset"] = asset_url
    templates.env.globals["reply_texts"] = {"refusal": DEFAULT_VISIBLE, "no_context": NO_CONTEXT,
                                            "technical": TECHNICAL}
    app.state.templates = templates
    app.state.settings = settings
    app.add_middleware(BodyLimitMiddleware, limit=MAX_API_BODY_BYTES,
                       post_limits={"/api/v1/documents": 4 * ((MAX_UPLOAD + 2) // 3) + 16384})
    # Заголовки безопасности должны попасть и на ответ 413 от ограничителя тела.
    app.add_middleware(SecurityHeadersMiddleware)
    app.mount("/static", StaticFiles(directory=str(BASE_DIR / "ui" / "static")), name="static")

    for router in (health_router, auth_router, chat_router, journal_router, admin_router):
        app.include_router(router)

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(error_body(exc.code, str(exc), trace_id(request)),
                            status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def handle_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        """Преобразует ошибки проверки входных полей в единый ответ Filter."""
        log.info("validation_failed fields=%s",
                 sorted({str(item["loc"][-1]) for item in exc.errors()}))
        return JSONResponse(error_body("validation_error", "Некорректные данные",
                                       trace_id(request)), status_code=422)

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        """Скрывает внутренние детали необработанной ошибки от клиента."""
        log.exception("unhandled_error path=%s", request.url.path)
        return JSONResponse(error_body("internal_error", "Внутренняя ошибка",
                                       trace_id(request)), status_code=500)

    return app


def main() -> None:
    """Запускает сервер Filter при прямом вызове модуля."""
    import uvicorn

    settings = Settings.from_env()
    uvicorn.run("src.filter.api.app:create_app", factory=True, host=settings.host,
                port=settings.port, ssl_certfile=settings.tls_cert_file,
                ssl_keyfile=settings.tls_key_file, proxy_headers=False,
                server_header=False, date_header=False)


if __name__ == "__main__":
    main()
