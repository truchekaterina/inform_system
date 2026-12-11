-- filter_db, миграция 0007: право API на обновление snapshot_refs при upsert сообщения.
BEGIN;

GRANT UPDATE (snapshot_refs) ON messages TO filter_api;

COMMIT;
