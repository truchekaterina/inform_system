"""Сборка зависимостей FastAPI и доступ к общему состоянию приложения."""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request

from src.common.config import Settings
from src.common.db import Database
from src.common.errors import Forbidden
from src.filter.adapters.deepseek import DeepSeekModel
from src.filter.adapters.model import TemplateModel
from src.filter.repositories.accounts import AccountRepository, Session
from src.filter.repositories.admin import AdminRepository
from src.filter.repositories.journal import JournalRepository
from src.filter.repositories.turns import ChatRepository
from src.filter.services.auth import AuthService
from src.filter.services.chat import ChatService

CHAT_ROLES = frozenset({"employee"})
JOURNAL_ROLES = frozenset({"specialist", "auditor"})
ADMIN_ROLES = frozenset({"admin"})
MONITORING_ROLES = JOURNAL_ROLES | ADMIN_ROLES


@dataclass(frozen=True)
class Core:
    """Общие для приложения сервисы и репозитории. Роль проверяется для каждого запроса."""
    settings: Settings
    filter_db: Database
    accounts: AccountRepository
    auth: AuthService
    chat: ChatService
    journal: JournalRepository
    admin: AdminRepository

    def require_roles(self, session: Session, roles: frozenset[str]) -> None:
        """Отклоняет запрос до выполнения операции, если роль сессии не входит в разрешённые."""
        if session.account.role not in roles:
            raise Forbidden("Недостаточно прав")


def get_core(request: Request) -> Core:
    """Получает зависимости, собранные при запуске этого экземпляра Filter."""
    return request.app.state.core


def current_session(request: Request, core: Core = Depends(get_core)) -> Session:
    """Требует действующую сессию до проверки прикладной роли."""
    from src.filter.api.security import require_session
    return require_session(request, core.auth)


def require_page_csrf(request: Request, session: Session = Depends(current_session),
                      core: Core = Depends(get_core)) -> None:
    """Если браузер сохранил только sid, предлагаем заново войти до работы с формами."""
    from src.filter.api.security import CSRF_COOKIE

    # Здесь нет заголовка формы. На изменяющих запросах require_csrf независимо
    # проверяет и заголовок, и cookie, и их привязку к сессии.
    if not core.auth.csrf_ok(session, request.cookies.get(CSRF_COOKIE)):
        raise HTTPException(status_code=303, headers={"Location": "/login"})


def employee_session(session: Session = Depends(current_session),
                     core: Core = Depends(get_core)) -> Session:
    """Ограничивает чат ролью сотрудника. Владельца сообщения проверяет также запрос к БД."""
    core.require_roles(session, CHAT_ROLES)
    return session


def journal_session(session: Session = Depends(current_session),
                    core: Core = Depends(get_core)) -> Session:
    """Допускает к карточкам специалиста и аудитора. Запись осмотра требует отдельного права."""
    core.require_roles(session, JOURNAL_ROLES)
    return session


def monitoring_session(session: Session = Depends(current_session),
                       core: Core = Depends(get_core)) -> Session:
    """Разрешает сводную статистику в том числе администратору без доступа к карточкам."""
    core.require_roles(session, MONITORING_ROLES)
    return session


def admin_session(session: Session = Depends(current_session),
                  core: Core = Depends(get_core)) -> Session:
    """Ограничивает управление политикой и каталогом ролью администратора."""
    core.require_roles(session, ADMIN_ROLES)
    return session


def build_core(settings: Settings, filter_db: Database) -> Core:
    """Связывает репозитории с сервисами и выбирает модель по настройке при запуске."""
    accounts = AccountRepository(filter_db)
    auth = AuthService(accounts)
    turns = ChatRepository(filter_db)
    model = (DeepSeekModel(settings, can_transfer=turns.can_transfer)
             if settings.model_type == "deepseek" else TemplateModel())
    chat = ChatService(turns, model=model)
    return Core(settings=settings, filter_db=filter_db, accounts=accounts, auth=auth,
                chat=chat, journal=JournalRepository(filter_db), admin=AdminRepository(filter_db))
