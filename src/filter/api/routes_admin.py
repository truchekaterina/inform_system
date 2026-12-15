"""HTML и API администратора для каталога, политик и состояния доставки.
Данные поступают из административного репозитория и сервиса мониторинга.
Загрузка, утверждение и индексация выполняются независимо.
"""
from __future__ import annotations

from base64 import b64decode
from contextlib import contextmanager
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

from src.common.errors import DomainDenial, NotFound, ValidationFailed
from src.filter.adapters.document_text import ImportFailure
from src.filter.adapters.e5 import local_model
from src.filter.api.deps import Core, admin_session, get_core, require_page_csrf
from src.filter.api.security import verify_mutation
from src.filter.domain.knowledge import FACT_NAMES
from src.filter.domain.limits import (
    MAX_MARKERS,
    MAX_PHRASES,
    MAX_SERIES_N,
    MAX_SERIES_T,
    MIN_SERIES_N,
    MIN_SERIES_T,
    form_limits,
)
from src.filter.domain.manifest import SnapshotError
from src.filter.domain.policy import parse_predicates
from src.filter.repositories.accounts import Session
from src.filter.repositories.snapshot import load_topics
from src.filter.services.document_import import upload_draft
from src.filter.services.document_review import (
    approve_document,
    check_document,
    document_card,
    index_document,
)
from src.filter.services.monitoring import filter_ready, registry_ready
from src.filter.services.policies import policy_view, publish_policy

router = APIRouter()


class PolicyIn(BaseModel):
    """Полная политика новой версии и ожидаемая активная версия (ТЗ §10)."""

    model_config = ConfigDict(extra="forbid")

    expected_version_id: UUID
    phrases: list[str] = Field(min_length=1, max_length=MAX_PHRASES)
    markers: list[str] = Field(min_length=1, max_length=MAX_MARKERS)
    n: int = Field(ge=MIN_SERIES_N, le=MAX_SERIES_N)
    t_seconds: int = Field(ge=MIN_SERIES_T, le=MAX_SERIES_T)
    predicate_specs: dict[str, dict[str, Any]]
    comment: str | None = Field(default=None, max_length=500)


@router.get("/admin", response_class=HTMLResponse,
            dependencies=[Depends(require_page_csrf)])
def admin_page(request: Request, section: Literal["overview", "knowledge", "sources", "policy", "delivery"] = "overview",
               session: Session = Depends(admin_session),
               core: Core = Depends(get_core)):
    """Формирует только данные выбранного раздела управления для сессии администратора."""
    context = {"title": "Администрирование", "account": session.account, "section": section,
               "limits": form_limits()}
    if section in ("overview", "knowledge", "sources"):
        context.update(core.admin.catalog())
    if section in ("knowledge", "policy"):
        with core.filter_db.transaction(readonly=True) as conn:
            context["topics"] = load_topics(conn)
            context["labels"] = FACT_NAMES
    if section in ("overview", "delivery"):
        context["ready"] = filter_ready(core.settings, core.filter_db)
        context["registry"] = registry_ready(core.settings)
        context["outbox"] = core.admin.outbox_counts()
        context.update(core.admin.delivery_health())
    if section == "policy":
        context["versions"], context["total"] = core.admin.policy_versions(100)
    if section in ("overview", "policy"):
        context["policy"] = core.admin.active_policy()
    return request.app.state.templates.TemplateResponse(
        request=request, name="admin.html", context=context)


@router.get("/admin/documents/{version}", response_class=HTMLResponse,
            dependencies=[Depends(require_page_csrf)])
def document_page(version: UUID, request: Request, session: Session = Depends(admin_session),
                  core: Core = Depends(get_core)):
    """Находит конкретную версию и её историю в пределах того же источника и документа."""
    card = document_card(core.filter_db, version)
    return request.app.state.templates.TemplateResponse(
        request=request, name="admin.html",
        context={"title": card["doc"]["title"], "account": session.account,
                 "section": "knowledge", "labels": FACT_NAMES, "limits": form_limits(),
                 **card})


@router.get("/api/v1/rules")
def read_rules(session: Session = Depends(admin_session), core: Core = Depends(get_core)):
    """Возвращает действующую политику для административной формы."""
    policy = core.admin.active_policy()
    if policy is None:
        raise NotFound("Активная политика не задана")
    return policy_view(policy)


def admin_actor(request: Request, session: Session = Depends(admin_session),
                core: Core = Depends(get_core)) -> UUID:
    """Подтверждает изменяющий запрос администратора и возвращает его идентификатор."""
    verify_mutation(request, session, core.auth, core.settings.app_origin)
    return session.account.user_id


@router.put("/api/v1/rules", status_code=201)
def update_rules(payload: PolicyIn, actor: UUID = Depends(admin_actor),
                 core: Core = Depends(get_core)):
    """Проверяет запрос на изменение и сохраняет новую версию с автором из сессии."""
    version_id = publish_policy(
        core.filter_db, phrases=payload.phrases, markers=payload.markers, n=payload.n,
        t_seconds=payload.t_seconds, predicate_specs=payload.predicate_specs,
        expected_version_id=payload.expected_version_id,
        author_id=actor, comment=payload.comment)
    return {"version_id": str(version_id)}


@router.get("/api/v1/rules/versions")
def policy_versions(limit: int = Query(50, ge=1, le=200),
                    session: Session = Depends(admin_session),
                    core: Core = Depends(get_core)):
    """Выдаёт страницу истории политик для выбора версии."""
    items, total = core.admin.policy_versions(limit)
    return {"items": items, "total": total}


@router.get("/api/v1/rules/versions/{version_id}")
def policy_version(version_id: UUID, session: Session = Depends(admin_session),
                   core: Core = Depends(get_core)):
    """Загружает конкретную сохранённую политику по идентификатору."""
    policy = core.admin.policy_version(version_id)
    if policy is None:
        raise NotFound("Версия политики не найдена")
    return policy_view(policy)


@router.get("/api/v1/sources")
def list_sources(session: Session = Depends(admin_session),
                 core: Core = Depends(get_core)):
    """Показывает состояние источников администратору."""
    return {"items": core.admin.list_sources()}


@router.get("/api/v1/documents")
def list_documents(limit: int = Query(100, ge=1, le=500),
                   session: Session = Depends(admin_session),
                   core: Core = Depends(get_core)):
    """Метаданные документов без текстов (ТЗ §10)."""
    return {"items": core.admin.list_documents(limit)}


@router.get("/api/v1/knowledge/facts")
def list_facts(limit: int = Query(100, ge=1, le=500),
               session: Session = Depends(admin_session),
               core: Core = Depends(get_core)):
    """Возвращает ограниченную выборку записей графа для просмотра."""
    return {"items": core.admin.list_facts(limit)}


class Upload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(max_length=255)
    content: str
    source: str
    document: str = ""
    version: str = "v1"
    title: str
    topic: str
    facts: list[str] = Field(default_factory=list, max_length=64)


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    facts: list[str] | None = Field(default=None, max_length=64)
    replaces: str | None = Field(default=None, max_length=32)
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")


@contextmanager
def document_errors():
    try:
        yield
    except ImportFailure as exc:
        raise ValidationFailed(str(exc)) from None
    except DomainDenial as exc:
        message = {
            "danger_phrase": "В тексте обнаружена запрещённая фраза.",
            "knowledge_conflict": "Выбранное значение противоречит действующим фактам графа.",
            "knowledge_unverifiable": "Граф или политика не подтверждает выбранные факты. Проверьте значения и единицы.",
            "source_invalid_version": "Источник не подтверждает эту версию документа.",
            "technical_error": "Не удалось проверить действующий граф и политику.",
        }.get(exc.reason_code, "Проверка происхождения документа не пройдена.")
        raise ValidationFailed(message) from None
    except SnapshotError:
        raise ValidationFailed("Не удалось проверить данные источника, графа или политики.") from None
    except ValueError:
        raise ValidationFailed("Проверьте файл, источник и выбранные факты.") from None


@router.post("/api/v1/rules/validate")
def validate_rules(payload: dict[str, Any], actor: UUID = Depends(admin_actor)):
    """Проверка формата при переключении редактора ничего не публикует."""
    return {name: spec.as_dict() for name, spec in parse_predicates(payload).items()}


@router.post("/api/v1/documents", status_code=201)
def upload_document(payload: Upload, actor: UUID = Depends(admin_actor), core: Core = Depends(get_core)):
    with document_errors():
        return upload_draft(core.filter_db, source=payload.source, document=payload.document,
                            version=payload.version, topic=payload.topic, title=payload.title,
                            name=payload.name, data=b64decode(payload.content, validate=True),
                            fact_ids=payload.facts, actor=actor)


@router.post("/api/v1/documents/{version}/check")
def check_version(version: UUID, actor: UUID = Depends(admin_actor), core: Core = Depends(get_core)):
    with document_errors():
        return {"fingerprint": check_document(core.filter_db, version)}


@router.post("/api/v1/documents/{version}/approve")
def approve_version(version: UUID, payload: Approval, actor: UUID = Depends(admin_actor),
                    core: Core = Depends(get_core)):
    with document_errors():
        return {"manifest": approve_document(core.filter_db, version, payload.fingerprint, actor=actor,
                                             facts=payload.facts, replaces=payload.replaces)}


@router.post("/api/v1/documents/{version}/index")
def index_version(version: UUID, actor: UUID = Depends(admin_actor), core: Core = Depends(get_core)):
    with document_errors():
        return {"chunks": index_document(core.filter_db, version, local_model(), actor=actor)}
