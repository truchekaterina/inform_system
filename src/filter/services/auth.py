"""Аутентификация и управление сессиями Filter.
Проверяет пароль и ограничивает повторные попытки входа. Уровень API
передаёт токены через cookie и проверяет полномочия для каждого маршрута.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from src.common.clock import utcnow
from src.common.crypto import equal, new_token, token_hash
from src.common.errors import Unauthorized
from src.filter.repositories.accounts import AccountRepository, Session
from src.filter.services.ratelimit import RateWindow, monotonic_now

SESSION_TTL = timedelta(hours=8)
LOGIN_LIMIT = 5
LOGIN_WINDOW = timedelta(minutes=5)
MIN_PASSWORD_LENGTH = 12

_HASHER = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
_DUMMY_HASH = _HASHER.hash("dummy-password-for-timing")


def hash_password(password: str) -> str:
    """Создаёт хеш Argon2 для хранения вместо открытого пароля."""
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError("weak_password")
    return _HASHER.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """Сверяет пароль с сохранённым хешем для решения о входе."""
    try:
        return _HASHER.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError, ValueError):
        return False


class LoginLimiter(RateWindow):
    """В окне входа учитываем только неуспешные попытки."""

    def __init__(self, limit: int = LOGIN_LIMIT, window: timedelta = LOGIN_WINDOW,
                 clock: Callable[[], datetime] = monotonic_now, *, capacity: int = 4096) -> None:
        super().__init__(limit, window, clock, capacity=capacity)

    def fail(self, key: str) -> None:
        self.hit(key)


@dataclass(frozen=True)
class SessionBundle:
    """Объединяет сессию и исходные токены для установки cookie при входе."""
    token: str
    csrf_token: str
    session: Session


class AuthService:
    """Проверяет учётные данные, создаёт сессии и подтверждает токены защищённых запросов."""
    def __init__(self, accounts: AccountRepository, limiter: LoginLimiter | None = None,
                 clock: Callable[[], datetime] | None = None) -> None:
        self._accounts = accounts
        self._limiter = limiter or LoginLimiter(clock=clock or monotonic_now)
        self._clock = clock or utcnow

    def login(self, login: str, password: str, client_key: str = "-") -> SessionBundle:
        """Ограничивает попытки для пары логина и клиента. После проверки пароля
        возвращает токены для ответа, в БД передаёт только их хеши.
        """
        key = f"{login}|{client_key}"
        self._limiter.check(key)
        account = self._accounts.find_by_login(login)
        if account is None:
            # Выполняем дорогостоящую проверку и для неизвестного имени, чтобы
            # уменьшить различие времени ответа при переборе логинов.
            verify_password(_DUMMY_HASH, password)
            self._limiter.fail(key)
            raise Unauthorized("Неверный логин или пароль")
        if not account.active or not verify_password(account.password_hash, password):
            self._limiter.fail(key)
            raise Unauthorized("Неверный логин или пароль")
        self._limiter.reset(key)
        token = new_token()
        csrf = new_token()
        expires_at = self._clock() + SESSION_TTL
        session_id = self._accounts.create_session(account.user_id, token_hash(token),
                                                   token_hash(csrf), expires_at)
        session = Session(session_id=session_id, account=account,
                          csrf_token_hash=token_hash(csrf), expires_at=expires_at)
        return SessionBundle(token=token, csrf_token=csrf, session=session)

    def authenticate(self, token: str | None) -> Session | None:
        """Ищет активную сессию по хешу представленного токена."""
        if not token:
            return None
        return self._accounts.active_session(token_hash(token))

    def csrf_ok(self, session: Session, token: str | None) -> bool:
        """Проверяет привязку токена запроса к конкретной серверной сессии."""
        if not token:
            return False
        return equal(token_hash(token), session.csrf_token_hash)

    def logout(self, token: str | None) -> None:
        """Отзывает сессию по хешу токена, даже если его копия осталась у клиента."""
        if token:
            self._accounts.revoke(token_hash(token))
