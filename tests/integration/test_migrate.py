"""Сбой журнала и повторные запуски на выделенной тестовой базе."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from scripts.migrate import MigrationError, apply

pytestmark = pytest.mark.integration


def test_atomic_parallel_migrations(prepared, owner, owner_conninfo, tmp_path):
    name = f"test_{uuid4().hex}.sql"
    path = tmp_path / name
    # Искусственный отказ именно на INSERT журнала после успешного DDL.
    path.write_text(f"""-- старый формат
BEGIN;
CREATE TABLE migration_probe (id integer);
ALTER TABLE schema_migrations ADD CONSTRAINT probe CHECK (name <> '{name}');
COMMIT;
""", encoding="utf-8")
    with pytest.raises(MigrationError):
        apply(owner_conninfo, tmp_path, "test")
    assert owner.execute("SELECT to_regclass('migration_probe')").fetchone() == (None,)
    assert not owner.execute("SELECT 1 FROM schema_migrations WHERE name=%s", (name,)).fetchone()
    path.write_text("BEGIN; CREATE TABLE migration_probe (id integer);\nCOMMIT;", encoding="utf-8")
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(apply, owner_conninfo, tmp_path, "test") for _ in range(2)]
            assert sorted(job.result() for job in jobs) == [[], [f"test/{name}"]]
        assert apply(owner_conninfo, tmp_path, "test") == []
        assert owner.execute("SELECT count(*) FROM migration_probe").fetchone() == (0,)
    finally:
        owner.execute("DROP TABLE IF EXISTS migration_probe")
        owner.execute("DELETE FROM schema_migrations WHERE name=%s", (name,))
