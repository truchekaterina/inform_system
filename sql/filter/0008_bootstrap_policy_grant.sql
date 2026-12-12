-- filter_db, миграция 0008: bootstrap выполняется ролью filter_operator (сервис `cli`)
-- и заменяет активную политику на версию фикстур: деактивирует прежнюю и активирует новую.
-- Миграция 0005 выдавала operator только INSERT, поэтому UPDATE падал с InsufficientPrivilege
-- и `start.ps1` не мог выполнить bootstrap на существующей БД.
BEGIN;

GRANT UPDATE (active) ON policy_versions TO filter_operator;

COMMIT;
