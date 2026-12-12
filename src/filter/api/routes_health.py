"""Проверки живости и готовности."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from psycopg import Error
from psycopg_pool import PoolTimeout

from src.common.clock import utcnow
from src.common.errors import Unavailable
from src.filter.api.deps import Core, get_core
from src.filter.repositories.snapshot import SnapshotError, trusted_data_ready

router = APIRouter()


@router.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


def _ready(core: Core) -> bool:
    settings = core.settings
    if not settings.database_url_filter or not settings.app_origin.startswith("https://"):
        return False
    if settings.app_env != "test" and not (settings.tls_cert_file and settings.tls_key_file):
        return False
    try:
        with core.filter_db.transaction(readonly=True, isolation="REPEATABLE READ") as conn:
            return trusted_data_ready(conn, utcnow())
    except (Unavailable, Error, PoolTimeout, SnapshotError, ValueError):
        return False


@router.get("/readyz")
def readyz(core: Core = Depends(get_core)):
    if _ready(core):
        return {"status": "ready"}
    return JSONResponse({"status": "not_ready"}, status_code=503)


@router.get("/api/v1/health")
@router.get("/health")
def health(core: Core = Depends(get_core)):
    """Минимальная проверка для раздела 11 ТЗ: 200 или 503 без подробностей."""
    if _ready(core):
        return {"status": "ok"}
    return JSONResponse({"status": "not_ready"}, status_code=503)
