BEGIN;
-- Не назначаем бывшим аудиторам права специалиста. Сохраняем идентификаторы и роли для истории.
UPDATE sessions SET revoked_at=now() WHERE revoked_at IS NULL
    AND user_id IN (SELECT user_id FROM users WHERE role='auditor');
UPDATE users SET active=false WHERE role='auditor' AND active;
ALTER TABLE users DROP CONSTRAINT users_role_check,
    ADD CONSTRAINT users_role_check CHECK (role IN ('employee','specialist','admin')
        OR (role='auditor' AND NOT active));
COMMIT;
