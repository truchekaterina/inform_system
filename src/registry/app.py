"""Реестр карточек отказов: приём DTO v2 и выгрузка под ключом."""
from __future__ import annotations

import csv
import io
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, Header, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from psycopg import errors
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from src.common.canonical import payload_hash
from src.common.config import ConfigError, Settings
from src.common.contracts import Ack, CardEnvelope
from src.common.crypto import equal
from src.common.db import Database
from src.common.errors import AppError, Conflict, NotFound, Unauthorized, ValidationFailed
from src.common.logging import configure, get_logger


SERVICE_KEY_HEADER = "X-Service-Key"
log = get_logger(__name__)


def _authorize(request: Request, header: str | None, *, write: bool) -> None:
    settings: Settings = request.app.state.settings
    write_key = settings.write_key()
    read_key = settings.read_key()
    if write_key is None:
        raise Unauthorized("Служебный ключ не настроен")
    if not header:
        raise Unauthorized("Требуется служебный ключ")
    provided = header.encode("utf-8")
    if write:
        if not equal(provided, write_key):
            raise Unauthorized("Неверный служебный ключ")
        return
    if equal(provided, write_key) or (read_key is not None and equal(provided, read_key)):
        return
    raise Unauthorized("Неверный служебный ключ")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        configure()
        db = Database(settings.require_registry_db(), name="registry")
        db.open()
        if settings.write_key() is None:
            db.close()
            raise ConfigError("не задан SERVICE_WRITE_KEY_FILE")
        app.state.db = db
        app.state.settings = settings
        log.info("registry_started env=%s", settings.app_env)
        try:
            yield
        finally:
            db.close()

    app = FastAPI(title="Registry", version="2.0.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz(request: Request):
        if request.app.state.db.ping():
            return {"status": "ready"}
        return JSONResponse({"status": "not_ready"}, status_code=503)

    @app.post("/v2/cards")
    def accept(envelope: CardEnvelope, request: Request,
               x_service_key: str | None = Header(default=None)):
        _authorize(request, x_service_key, write=True)
        card = envelope.card.model_dump(mode="json")
        computed = payload_hash(card)
        if computed != envelope.payload_hash:
            raise ValidationFailed("payload_hash не совпадает с карточкой")
        db: Database = request.app.state.db
        inserted = False
        try:
            with db.transaction() as conn:
                now = conn.execute("SELECT clock_timestamp()").fetchone()[0]
                cur = conn.execute(
                    "INSERT INTO cards (event_id, request_id, user_id, topic_id, "
                    "policy_version_id, created_at, received_at, stage, reason_code, level, "
                    "payload_hash, card) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (event_id) DO NOTHING",
                    (card["event_id"], card["request_id"], card["user_id"], card["topic_id"],
                     card["policy_version_id"], card["created_at"], now, card["stage"],
                     card["reason_code"], card["level"], computed, Jsonb(card)))
                inserted = cur.rowcount == 1
                if not inserted:
                    stored = conn.execute(
                        "SELECT payload_hash FROM cards WHERE event_id = %s",
                        (card["event_id"],)).fetchone()
                    if stored is None or stored[0] != computed:
                        raise Conflict("payload_hash отличается от сохранённого")
                conn.execute(
                    "INSERT INTO deliveries (event_id, accepted_at, accepted_attempt) "
                    "VALUES (%s, %s, %s) ON CONFLICT (event_id) DO NOTHING",
                    (card["event_id"], now, envelope.attempt_no))
                first = conn.execute(
                    "SELECT accepted_at, accepted_attempt FROM deliveries WHERE event_id = %s",
                    (card["event_id"],)).fetchone()
                ack = Ack(schema_version=2, event_id=envelope.card.event_id,
                          accepted_at=first[0], attempt_no=envelope.attempt_no,
                          accepted_attempt=first[1], payload_hash=computed)
        except errors.UniqueViolation:
            raise Conflict("request_id уже зарегистрирован с другим событием") from None
        except errors.CheckViolation:
            raise ValidationFailed("Карточка не согласована с ограничениями реестра") from None
        return JSONResponse(content=ack.model_dump(mode="json"),
                            status_code=201 if inserted else 200)


    @app.get("/v2/cards/{event_id}")
    def card(event_id: str, request: Request, x_service_key: str | None = Header(default=None)):
        _authorize(request, x_service_key, write=False)
        with request.app.state.db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute("SELECT card, payload_hash, received_at FROM cards "
                            "WHERE event_id::text = %s", (event_id,))
                row = cur.fetchone()
        if row is None:
            raise NotFound("Карточка не найдена")
        return {"card": row["card"], "payload_hash": row["payload_hash"],
                "received_at": row["received_at"]}

    @app.get("/v2/cards")
    def list_cards(request: Request, limit: int = Query(50, ge=1, le=200),
                   reason_code: str | None = Query(None, max_length=64),
                   level: str | None = Query(None, max_length=2),
                   x_service_key: str | None = Header(default=None)):
        _authorize(request, x_service_key, write=False)
        clauses, params = [], []
        if reason_code:
            clauses.append("reason_code = %s")
            params.append(reason_code)
        if level:
            clauses.append("level = %s")
            params.append(level)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(limit)
        with request.app.state.db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(f"SELECT event_id, request_id, user_id, created_at, stage, "
                            f"reason_code, level, payload_hash FROM cards {where} "
                            f"ORDER BY created_at DESC LIMIT %s", tuple(params))
                rows = cur.fetchall()
        return {"items": rows}

    @app.get("/v2/cards.csv", response_class=PlainTextResponse)
    def export_csv(request: Request, start: datetime | None = None,
                   end: datetime | None = None,
                   reason_code: str | None = Query(None, max_length=64),
                   x_service_key: str | None = Header(default=None)):
        _authorize(request, x_service_key, write=False)
        clauses, params = [], []
        if start:
            clauses.append("created_at >= %s")
            params.append(start)
        if end:
            clauses.append("created_at < %s")
            params.append(end)
        if reason_code:
            clauses.append("reason_code = %s")
            params.append(reason_code)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with request.app.state.db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(f"SELECT event_id, request_id, user_id, created_at, stage, "
                            f"reason_code, level, payload_hash FROM cards {where} "
                            f"ORDER BY created_at DESC", tuple(params))
                rows = cur.fetchall()
        buffer = io.StringIO()
        writer = csv.writer(buffer, delimiter=";")
        writer.writerow(["event_id", "request_id", "user_id", "created_at", "stage",
                         "reason_code", "level", "payload_hash"])
        for row in rows:
            writer.writerow([str(row["event_id"]), str(row["request_id"]), str(row["user_id"]),
                             row["created_at"].isoformat(), row["stage"], row["reason_code"],
                             row["level"] or "", row["payload_hash"]])
        return PlainTextResponse(buffer.getvalue(), media_type="text/csv; charset=utf-8",
                                 headers={"Content-Disposition":
                                          'attachment; filename="cards.csv"'})

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError):
        return JSONResponse({"error": exc.code, "message": str(exc)},
                            status_code=exc.status_code)

    return app


def main() -> None:
    import uvicorn

    settings = Settings.from_env()
    uvicorn.run("src.registry.app:create_app", factory=True, host=settings.host,
                port=settings.port, ssl_certfile=settings.tls_cert_file,
                ssl_keyfile=settings.tls_key_file, proxy_headers=False,
                server_header=False, date_header=False)


if __name__ == "__main__":
    main()
