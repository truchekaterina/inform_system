-- filter_db, миграция 0006: операторский retry очищает lease задачи и сбрасывает ошибку.
BEGIN;

GRANT UPDATE (lease_until, lease_token) ON outbox TO filter_operator;

COMMIT;
