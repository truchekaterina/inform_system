"""HTTP-интерфейс Registry для приёма, чтения и выгрузки карточек.
Проверяет служебный доступ и передаёт запись репозиторию отдельной базы.
Пользовательские сессии Filter здесь не используются.
"""
from __future__ import annotations

import csv
import io
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse

from src.common.config import ConfigError, Settings
from src.common.contracts import LEVELS, MAX_CARD_BYTES, REASON_CODES, CardEnvelope
from src.common.crypto import equal
from src.common.db import Database
from src.common.errors import AppError, NotFound, Unauthorized, error_body
from src.common.logging import configure, get_logger
from src.common.middleware import BodyLimitMiddleware, trace_id
from src.registry.repository import RegistryRepository


def _csv_cell(value: object) -> str:
    """Исключаем интерпретацию текста как формулы при открытии выгрузки."""
    text = str(value)
    if text.lstrip("\ufeff \t\r\n").startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")) or text.startswith(("\t", "\r", "\n")):
        return "'" + text
    return text


def _csv_row(row) -> list[str]:
    """Применяем один формат и экранирование ко всем столбцам выгрузки."""
    return [_csv_cell(row[name].isoformat() if name == "created_at" else
                      "" if row[name] is None else row[name]) for name in CSV_HEADER]


CSV_HEADER = ["event_id", "request_id", "user_id", "created_at", "stage", "reason_code",
              "level", "payload_hash"]
log = get_logger(__name__)


def _authorize(request: Request, header: str | None, *, write: bool) -> None:
    """Проверяет служебный ключ для требуемого вида доступа до обращения к данным."""
    settings: Settings = request.app.state.settings
    write_key = settings.write_key()
    read_key = settings.read_key()
    if write_key is None:
        raise Unauthorized("Служебный ключ не настроен")
    if not header:
        raise Unauthorized("Требуется служебный ключ")
    provided = header.encode("utf-8")
    # Для записи подходит только ключ отправителя. Чтение доступно также
    # с отдельным ключом, который не даёт права регистрировать события.
    if write:
        if not equal(provided, write_key):
            raise Unauthorized("Неверный служебный ключ")
        return
    if equal(provided, write_key) or (read_key is not None and equal(provided, read_key)):
        return
    raise Unauthorized("Неверный служебный ключ")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Создаёт приложение реестра с собственным пулом БД и обработчиками ошибок."""
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        """Открывает подключение реестра на время работы приложения."""
        configure()
        db = Database(settings.require_registry_db(), name="registry")
        db.open()
        if settings.write_key() is None:
            db.close()
            raise ConfigError("не задан SERVICE_WRITE_KEY_FILE")
        app.state.db = db
        app.state.repo = RegistryRepository(db)
        app.state.settings = settings
        log.info("registry_started env=%s", settings.app_env)
        try:
            yield
        finally:
            db.close()

    app = FastAPI(title="Registry", version="5.0.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(BodyLimitMiddleware, limit=MAX_CARD_BYTES)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        """Проверяет, что HTTP-процесс отвечает."""
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz(request: Request):
        """Проверяет доступность базы перед приёмом работы."""
        if request.app.state.db.ping():
            return {"status": "ready"}
        return JSONResponse({"status": "not_ready"}, status_code=503)

    @app.get("/db/v1/health")
    def health(request: Request):
        """Сообщает состояние реестра без передачи содержимого карточек."""
        if request.app.state.db.ping():
            return {"status": "ok"}
        return JSONResponse({"status": "not_ready"}, status_code=503)

    @app.get("/db/v1/codes")
    def codes(request: Request, x_service_key: str | None = Header(default=None)):
        """Возвращает справочник причин для авторизованного клиента реестра."""
        _authorize(request, x_service_key, write=False)
        return {"items": list(REASON_CODES)}

    @app.get("/db/v1/levels")
    def levels(request: Request, x_service_key: str | None = Header(default=None)):
        """Предоставляет обозначения уровней событий при наличии права чтения."""
        _authorize(request, x_service_key, write=False)
        return {"items": list(LEVELS)}

    @app.post("/db/v1/cards")
    def accept(envelope: CardEnvelope, request: Request,
               x_service_key: str | None = Header(default=None)):
        """Принимает проверенный по схеме конверт и подтверждает сохранение или согласованный повтор."""
        _authorize(request, x_service_key, write=True)
        ack, inserted = request.app.state.repo.accept(
            envelope.card.model_dump(mode="json"), envelope.attempt_no, envelope.payload_hash)
        return JSONResponse(content=ack.model_dump(mode="json"),
                            status_code=201 if inserted else 200)

    @app.get("/db/v1/cards/{event_id}")
    def card(event_id: str, request: Request, x_service_key: str | None = Header(default=None)):
        """Возвращает одну карточку с данными регистрации при наличии права чтения."""
        _authorize(request, x_service_key, write=False)
        row = request.app.state.repo.get(event_id)
        if row is None:
            raise NotFound("Карточка не найдена")
        return {"card": row["card"], "payload_hash": row["payload_hash"],
                "received_at": row["received_at"]}

    @app.get("/db/v1/cards")
    def list_cards(request: Request, limit: int = Query(50, ge=1, le=200),
                   reason_code: str | None = Query(None, max_length=64),
                   level: str | None = Query(None, max_length=2),
                   x_service_key: str | None = Header(default=None)):
        """Предоставляет постраничную выборку для клиентов с правом чтения."""
        _authorize(request, x_service_key, write=False)
        items = request.app.state.repo.list_cards(limit=limit, reason_code=reason_code,
                                                  level=level)
        return {"items": items, "total": len(items)}

    @app.get("/db/v1/cards.csv", response_class=PlainTextResponse)
    def export_csv(request: Request, start: datetime | None = None,
                   end: datetime | None = None,
                   reason_code: str | None = Query(None, max_length=64),
                   x_service_key: str | None = Header(default=None)):
        """Формирует выгрузку из разрешённых полей зарегистрированных событий."""
        _authorize(request, x_service_key, write=False)
        rows = request.app.state.repo.export(start=start, end=end, reason_code=reason_code)
        buffer = io.StringIO()
        writer = csv.writer(buffer, delimiter=";")
        writer.writerow(CSV_HEADER)
        writer.writerows(_csv_row(row) for row in rows)
        return PlainTextResponse(buffer.getvalue(), media_type="text/csv; charset=utf-8",
                                 headers={"Content-Disposition":
                                          'attachment; filename="cards.csv"'})

    @app.exception_handler(RequestValidationError)
    async def handle_validation(request: Request, exc: RequestValidationError):
        """Возвращает ошибку контракта без повторения содержимого карточки."""
        log.info("validation_failed path=%s", request.url.path)
        return JSONResponse(error_body("validation_error", "Некорректные данные",
                                       trace_id(request)), status_code=422)

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError):
        return JSONResponse(error_body(exc.code, str(exc), trace_id(request)),
                            status_code=exc.status_code)

    return app


def main() -> None:
    """Запускает HTTP-сервис реестра с настройками окружения."""
    import uvicorn

    settings = Settings.from_env()
    uvicorn.run("src.registry.app:create_app", factory=True, host=settings.host,
                port=settings.port, ssl_certfile=settings.tls_cert_file,
                ssl_keyfile=settings.tls_key_file, proxy_headers=False,
                server_header=False, date_header=False)


if __name__ == "__main__":
    main()

