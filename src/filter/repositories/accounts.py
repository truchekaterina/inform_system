"""Пользователи и серверные сессии."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.rows import dict_row

from src.common.db import Database


ROLES = ("employee", "specialist", "auditor", "admin")


@dataclass(frozen=True)
class Account:
    user_id: UUID
    login: str
    role: str
    active: bool
    password_hash: str = ""


@dataclass(frozen=True)
class Session:
    session_id: UUID
    account: Account
    csrf_token_hash: str
    expires_at: datetime


class AccountRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def _one(self, sql: str, params: tuple[Any, ...]) -> Account | None:
        with self._db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(sql, params)
                row = cur.fetchone()
        if row is None:
            return None
        return Account(user_id=row["user_id"], login=row["login"], role=row["role"],
                       active=bool(row["active"]), password_hash=row["password_hash"])

    def find_by_login(self, login: str) -> Account | None:
        return self._one("SELECT user_id, login, role, active, password_hash FROM users "
                         "WHERE login = %s", (login,))

    def get(self, user_id: UUID) -> Account | None:
        return self._one("SELECT user_id, login, role, active, password_hash FROM users "
                         "WHERE user_id = %s", (user_id,))

    def create(self, login: str, role: str, password_hash: str) -> Account:
        if role not in ROLES:
            raise ValueError("invalid_role")
        user_id = uuid4()
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO users (user_id, login, role, password_hash, created_at) "
                         "VALUES (%s, %s, %s, %s, clock_timestamp())",
                         (user_id, login, role, password_hash))
        return Account(user_id=user_id, login=login, role=role, active=True,
                       password_hash=password_hash)

    def set_active(self, login: str, active: bool) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE users SET active = %s WHERE login = %s", (active, login))

    def set_password(self, login: str, password_hash: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE users SET password_hash = %s WHERE login = %s",
                         (password_hash, login))

    def create_session(self, user_id: UUID, token_hash: str, csrf_token_hash: str,
                       expires_at: datetime) -> UUID:
        session_id = uuid4()
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO sessions (session_id, user_id, token_hash, csrf_token_hash, "
                "created_at, expires_at) VALUES (%s, %s, %s, %s, clock_timestamp(), %s)",
                (session_id, user_id, token_hash, csrf_token_hash, expires_at))
        return session_id

    def active_session(self, token_hash: str) -> Session | None:
        with self._db.transaction(readonly=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT s.session_id, s.csrf_token_hash, s.expires_at, u.user_id, u.login, "
                    "u.role, u.active, u.password_hash FROM sessions s "
                    "JOIN users u ON u.user_id = s.user_id "
                    "WHERE s.token_hash = %s AND s.revoked_at IS NULL "
                    "AND s.expires_at > clock_timestamp() AND u.active", (token_hash,))
                row = cur.fetchone()
        if row is None:
            return None
        account = Account(user_id=row["user_id"], login=row["login"], role=row["role"],
                          active=bool(row["active"]), password_hash=row["password_hash"])
        return Session(session_id=row["session_id"], account=account,
                       csrf_token_hash=row["csrf_token_hash"], expires_at=row["expires_at"])

    def revoke(self, token_hash: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE sessions SET revoked_at = clock_timestamp() "
                         "WHERE token_hash = %s AND revoked_at IS NULL", (token_hash,))

    def purge_expired(self, conn: Connection) -> int:
        cur = conn.execute("UPDATE sessions SET revoked_at = clock_timestamp() "
                           "WHERE revoked_at IS NULL AND expires_at <= clock_timestamp()")
        return cur.rowcount
