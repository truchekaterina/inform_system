"""Пароли, лимиты попыток и серверные сессии."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from src.common.errors import RateLimited, Unauthorized
from src.filter.repositories.accounts import Account, Session
from src.filter.services.auth import (
    SESSION_TTL,
    AuthService,
    LoginLimiter,
    hash_password,
    verify_password,
)
from src.filter.services.ratelimit import RateWindow


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 1, 1, 12, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now += timedelta(seconds=seconds)


def test_password_hash_roundtrip():
    digest = hash_password("правильный-длинный-пароль")
    assert digest.startswith("$argon2id$")
    assert verify_password(digest, "правильный-длинный-пароль")
    assert not verify_password(digest, "другой-пароль-длинный")


def test_short_password_rejected():
    with pytest.raises(ValueError):
        hash_password("short")


def test_verify_rejects_garbage_hash():
    assert not verify_password("not-a-hash", "x")


def test_limiter_blocks_after_five_failures():
    clock = Clock()
    limiter = LoginLimiter(clock=clock)
    for _ in range(5):
        limiter.fail("user|1.2.3.4")
    with pytest.raises(RateLimited):
        limiter.check("user|1.2.3.4")
    clock.advance(301)
    limiter.check("user|1.2.3.4")


def test_limiter_reset():
    clock = Clock()
    limiter = LoginLimiter(clock=clock)
    for _ in range(5):
        limiter.fail("user|ip")
    limiter.reset("user|ip")
    limiter.check("user|ip")


def test_rate_window_allows_thirty_per_minute():
    clock = Clock()
    window = RateWindow(clock=clock)
    for _ in range(30):
        window.hit("user")
    with pytest.raises(RateLimited):
        window.hit("user")
    clock.advance(61)
    window.hit("user")


def test_rate_window_is_per_key():
    clock = Clock()
    window = RateWindow(clock=clock)
    for _ in range(30):
        window.hit("a")
    window.hit("b")


class FakeAccounts:
    def __init__(self) -> None:
        self.account = Account(user_id=uuid4(), login="employee", role="employee", active=True,
                               password_hash=hash_password("правильный-длинный-пароль"))
        self.sessions: dict[str, tuple[UUID, str, datetime]] = {}

    def find_by_login(self, login):
        return self.account if login == self.account.login else None

    def create_session(self, user_id, token_hash, csrf_token_hash, expires_at):
        session_id = uuid4()
        self.sessions[token_hash] = (session_id, csrf_token_hash, expires_at)
        return session_id

    def active_session(self, token_hash):
        data = self.sessions.get(token_hash)
        if data is None:
            return None
        return Session(session_id=data[0], account=self.account, csrf_token_hash=data[1],
                       expires_at=data[2])

    def revoke(self, token_hash):
        self.sessions.pop(token_hash, None)


def test_login_issues_session_and_csrf():
    clock = Clock()
    service = AuthService(FakeAccounts(), clock=clock)
    bundle = service.login("employee", "правильный-длинный-пароль", "10.0.0.1")
    assert bundle.session.expires_at == clock.now + SESSION_TTL
    session = service.authenticate(bundle.token)
    assert session is not None
    assert service.csrf_ok(session, bundle.csrf_token)
    assert not service.csrf_ok(session, "чужой")


def test_login_failure_is_unauthorized():
    service = AuthService(FakeAccounts(), clock=Clock())
    with pytest.raises(Unauthorized):
        service.login("employee", "неверный-длинный-пароль")
    with pytest.raises(Unauthorized):
        service.login("нет-такого", "правильный-длинный-пароль")


def test_login_locks_after_five_failures():
    service = AuthService(FakeAccounts(), clock=Clock())
    for _ in range(5):
        with pytest.raises(Unauthorized):
            service.login("employee", "неверный-длинный-пароль", "10.0.0.2")
    with pytest.raises(RateLimited):
        service.login("employee", "неверный-длинный-пароль", "10.0.0.2")


def test_logout_revokes_session():
    service = AuthService(FakeAccounts(), clock=Clock())
    bundle = service.login("employee", "правильный-длинный-пароль")
    service.logout(bundle.token)
    assert service.authenticate(bundle.token) is None


def test_authenticate_without_token():
    service = AuthService(FakeAccounts(), clock=Clock())
    assert service.authenticate(None) is None


def test_full_window_keeps_active_keys_until_expiry():
    clock = Clock()
    limiter = RateWindow(1, clock=clock, capacity=2)
    limiter.hit("first")
    clock.advance(10)
    limiter.hit("second")
    with pytest.raises(RateLimited):
        limiter.hit("third")
    clock.advance(50)
    limiter.hit("third")
    with pytest.raises(RateLimited):
        limiter.hit("second")


def test_parallel_hits_respect_limit():
    from concurrent.futures import ThreadPoolExecutor

    limiter = RateWindow(3, clock=Clock(), capacity=1)

    def try_hit(_):
        try:
            limiter.hit("employee")
        except RateLimited:
            return False
        return True

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(try_hit, range(20))) == 3


def test_login_capacity_and_exact_expiry():
    clock = Clock()
    limiter = LoginLimiter(limit=1, capacity=1, clock=clock)
    limiter.check("success")
    limiter.fail("first")
    with pytest.raises(RateLimited):
        limiter.check("second")
    clock.advance(300)
    limiter.fail("second")
    with pytest.raises(RateLimited):
        limiter.check("first")


@pytest.mark.parametrize("factory, seconds", [(LoginLimiter, 300), (RateWindow, 60)])
def test_rate_window_on_fresh_runner(monkeypatch, factory, seconds):
    now = 0.0
    monkeypatch.setattr("src.filter.services.ratelimit.time.monotonic", lambda: now)
    limiter = factory(limit=1)
    limiter.check("user")
    limiter.hit("user")
    now = seconds - 0.01
    with pytest.raises(RateLimited):
        limiter.check("user")
    now = seconds
    limiter.hit("user")
