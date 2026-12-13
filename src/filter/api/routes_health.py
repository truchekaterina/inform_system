"""Маршруты состояния Filter. Разделяют отклик процесса и готовность данных.
Подробности внутренних сбоев не включаются в публичный ответ.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from src.filter.api.deps import Core, get_core
from src.filter.services.monitoring import filter_ready

router = APIRouter()


@router.get("/healthz")
def healthz() -> dict[str, str]:
    """Отвечает без обращения к БД для проверки жизнеспособности процесса."""
    return {"status": "ok"}


@router.get("/readyz")
def readyz(core: Core = Depends(get_core)):
    """Возвращает 503, пока обязательные компоненты Filter не готовы."""
    if filter_ready(core.settings, core.filter_db):
        return {"status": "ready"}
    return JSONResponse({"status": "not_ready"}, status_code=503)


@router.get("/api/v1/health")
@router.get("/health")
def health(core: Core = Depends(get_core)):
    """Минимальная проверка для раздела 11 ТЗ: 200 или 503 без подробностей."""
    if filter_ready(core.settings, core.filter_db):
        return {"status": "ok"}
    return JSONResponse({"status": "not_ready"}, status_code=503)
