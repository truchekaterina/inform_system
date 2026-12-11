"""Сборка FastAPI-приложения Filter (веб и API)."""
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
from src.common.errors import AppError
from src.common.logging import configure, get_logger
from src.filter.api.deps import build_core
from src.filter.api.routes_admin import router as admin_router
from src.filter.api.routes_auth import router as auth_router
from src.filter.api.routes_chat import router as chat_router
from src.filter.api.routes_health import router as health_router
from src.filter.api.routes_journal import router as journal_router
from src.filter.api.security import BodyLimitMiddleware, SecurityHeadersMiddleware


BASE_DIR = Path(__file__).resolve().parents[3]
log = get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        configure()
        db = Database(settings.require_filter_db(), name="filter")
        db.open()
        app.state.core = build_core(settings, db)
        log.info("filter_started env=%s", settings.app_env)
        try:
            yield
        finally:
            db.close()
            log.info("filter_stopped")

    app = FastAPI(title="Filter", version="2.0.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.templates = Jinja2Templates(directory=str(BASE_DIR / "ui" / "templates"))
    app.state.settings = settings
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(BodyLimitMiddleware)
    app.mount("/static", StaticFiles(directory=str(BASE_DIR / "ui" / "static")), name="static")

    for router in (health_router, auth_router, chat_router, journal_router, admin_router):
        app.include_router(router)

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse({"error": exc.code, "message": str(exc)},
                            status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def handle_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        fields = sorted({str(item["loc"][-1]) for item in exc.errors()})
        return JSONResponse({"error": "validation_error", "message": "Некорректные данные",
                             "fields": fields}, status_code=422)

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled_error path=%s", request.url.path)
        return JSONResponse({"error": "internal_error", "message": "Внутренняя ошибка"},
                            status_code=500)

    return app


def main() -> None:
    import uvicorn

    settings = Settings.from_env()
    uvicorn.run("src.filter.api.app:create_app", factory=True, host=settings.host,
                port=settings.port, ssl_certfile=settings.tls_cert_file,
                ssl_keyfile=settings.tls_key_file, proxy_headers=False,
                server_header=False, date_header=False)


if __name__ == "__main__":
    main()
