"""Общая подготовка тестовых БД для интеграционных и системных тестов."""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from psycopg import Connection
from src.common.db import Database

ROOT = Path(__file__).resolve().parents[1]
PASSWORDS = {"admin": "Test-admin-password-1",
             "specialist": "Test-specialist-password-1", "employee": "Test-employee-password-1"}


def _load_env() -> bool:
    path = ROOT / ".env.test"
    if not path.exists():
        return False
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())
    return True


ENV_LOADED = _load_env()


def conninfo(url_key: str, password_key: str) -> str:
    return f"{os.environ[url_key]} password={os.environ[password_key]} connect_timeout=5"


def require_env() -> None:
    if not ENV_LOADED:
        pytest.skip("нет .env.test: запустите scripts/setup_local_test.ps1")


@pytest.fixture(scope="session")
def filter_conninfo() -> str:
    require_env()
    return conninfo("TEST_DATABASE_URL_FILTER", "TEST_DATABASE_PASSWORD_FILTER")


@pytest.fixture(scope="session")
def operator_conninfo() -> str:
    require_env()
    return conninfo("TEST_DATABASE_URL_OPERATOR", "TEST_DATABASE_PASSWORD_OPERATOR")


@pytest.fixture(scope="session")
def worker_conninfo() -> str:
    require_env()
    return conninfo("TEST_DATABASE_URL_WORKER", "TEST_DATABASE_PASSWORD_WORKER")


@pytest.fixture(scope="session")
def registry_conninfo() -> str:
    require_env()
    return conninfo("TEST_DATABASE_URL_REGISTRY", "TEST_DATABASE_PASSWORD_REGISTRY")


@pytest.fixture(scope="session")
def owner_conninfo() -> str:
    require_env()
    url = os.environ["TEST_DATABASE_URL_MIGRATION_FILTER"]
    password = os.environ["TEST_DATABASE_PASSWORD_OWNER"]
    return f"{url} password={password} connect_timeout=5"


@pytest.fixture(scope="session")
def prepared(owner_conninfo, operator_conninfo) -> dict[str, str]:
    from scripts.bootstrap import bootstrap
    from scripts.migrate import apply

    require_env()
    apply(owner_conninfo, ROOT / "sql" / "filter", "filter")
    registry_owner = os.environ["TEST_DATABASE_URL_MIGRATION_REGISTRY"]
    apply(f"{registry_owner} password={os.environ['TEST_DATABASE_PASSWORD_OWNER']} "
          f"connect_timeout=5", ROOT / "sql" / "registry", "registry")
    db = Database(operator_conninfo, name="bootstrap")
    db.open()
    try:
        bootstrap(db, passwords=PASSWORDS)
    finally:
        db.close()
    return PASSWORDS


@pytest.fixture
def owner(owner_conninfo):
    with Connection.connect(owner_conninfo, autocommit=True) as conn:
        yield conn


@pytest.fixture
def registry_owner() -> Connection:
    require_env()
    url = os.environ["TEST_DATABASE_URL_MIGRATION_REGISTRY"]
    password = os.environ["TEST_DATABASE_PASSWORD_OWNER"]
    with Connection.connect(f"{url} password={password} connect_timeout=5",
                            autocommit=True) as conn:
        yield conn


@pytest.fixture
def clean(owner: Connection, prepared, operator_conninfo: str):
    """Сбрасывает изменяемые данные и возвращает манифест источников к fixtures."""
    owner.execute("DELETE FROM document_chunks")
    owner.execute("DELETE FROM documents WHERE document_id <> ALL(%s)",
                  (["access-rules", "leave-rules"],))
    from scripts.bootstrap import bootstrap

    db = Database(operator_conninfo, name="bootstrap-reset")
    db.open()
    try:
        bootstrap(db, passwords=prepared)
    finally:
        db.close()
    for table in ("chat_operations", "delivery_attempts", "outbox", "security_events", "messages", "sessions",
                  "audit_events"):
        owner.execute(f"TRUNCATE {table} CASCADE")
    yield


class TestEmbeddings:
    """Различимые единичные векторы для проверок конвейера без загрузки ONNX."""

    @staticmethod
    def offsets(text):
        return [(i, i + 1) for i in range(len(text))]

    @staticmethod
    def query(text):
        text = text.lower()
        axis = 0
        if "пароль" in text:
            axis = 2 if "отпуск" in text else 1
        elif "отпуск" in text:
            axis = 3
        elif "телескоп" in text or "пицц" in text:
            axis = 4
        vector = [0.] * 384
        vector[axis] = 1.
        return vector

    def passages(self, texts):
        return [self.query(text) for text in texts]


@pytest.fixture
def embeddings(monkeypatch):
    model = TestEmbeddings()
    monkeypatch.setattr("src.filter.services.chat.local_model", lambda: model)
    monkeypatch.setattr("src.filter.services.monitoring.local_model", lambda: model)
    return model


@pytest.fixture
def indexed(operator_db, embeddings):
    from src.filter.services.vector_search import reindex

    reindex(operator_db, embeddings)


@pytest.fixture
def filter_db(filter_conninfo, prepared, clean, indexed) -> Database:
    db = Database(filter_conninfo, name="filter-test")
    db.open()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def operator_db(operator_conninfo, prepared, clean) -> Database:
    db = Database(operator_conninfo, name="operator-test")
    db.open()
    try:
        yield db
    finally:
        db.close()
