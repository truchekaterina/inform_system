"""Права ролей filter_db: их достаточно для bootstrap и не шире необходимого."""
from __future__ import annotations


def _column_privilege(operator_db, column: str, privilege: str) -> bool:
    with operator_db.transaction() as conn:
        row = conn.execute(
            "SELECT has_column_privilege('filter_operator', 'policy_versions', %s, %s)",
            (column, privilege)).fetchone()
    return bool(row[0])


def test_operator_may_replace_active_policy(operator_db, prepared):
    """FIX-25: bootstrap под filter_operator деактивирует прежнюю версию политики.

    Без `UPDATE (active)` команда `cli bootstrap` падала с InsufficientPrivilege,
    и `scripts/start.ps1` не мог обновить политику на существующей базе.
    """
    assert _column_privilege(operator_db, "active", "UPDATE") is True


def test_operator_grant_is_column_scoped(operator_db, prepared):
    """Право выдано только на `active`: содержимое политики оператор не меняет."""
    assert _column_privilege(operator_db, "content_hash", "UPDATE") is False


def test_operator_cannot_forge_security_events(operator_db, prepared):
    """Право на политику не расширяет доступ к событиям ИБ."""
    with operator_db.transaction() as conn:
        row = conn.execute(
            "SELECT has_table_privilege('filter_operator', 'security_events', 'INSERT')"
        ).fetchone()
    assert bool(row[0]) is False


def test_api_cannot_modify_corpus_or_rules(filter_db):
    with filter_db.transaction(readonly=True) as conn:
        for table in ("documents", "document_chunks", "sources", "knowledge_facts", "policy_versions"):
            assert not conn.execute(
                "SELECT has_any_column_privilege(current_user, %s, 'INSERT, UPDATE') "
                "OR has_table_privilege(current_user, %s, 'DELETE')", (table, table)
            ).fetchone()[0]
        assert {role for role, in conn.execute("SELECT role FROM users WHERE active")} == {
            "employee", "specialist"}
