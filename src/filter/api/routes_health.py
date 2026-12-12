"""Проверки живости и готовности."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from src.filter.api.deps import Core, get_core

router = APIRouter()


@router.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz")
def readyz(core: Core = Depends(get_core)):
    if core.filter_db.ping():
        return {"status": "ready"}
    return JSONResponse({"status": "not_ready"}, status_code=503)


@router.get("/health")
def health(core: Core = Depends(get_core)):
    """Минимальная проверка для раздела 11 ТЗ: 200 или 503 без подробностей."""
    if core.filter_db.ping():
        return {"status": "ok"}
    return JSONResponse({"status": "not_ready"}, status_code=503)
