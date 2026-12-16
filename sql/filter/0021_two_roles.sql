BEGIN;
-- Сохраняем авторов старых записей без доступа к приложению.
UPDATE sessions SET revoked_at=now() WHERE revoked_at IS NULL
    AND user_id IN (SELECT user_id FROM users WHERE role IN ('admin','auditor'));
UPDATE users SET active=false WHERE role IN ('admin','auditor') AND active;
ALTER TABLE users DROP CONSTRAINT users_role_check,
    ADD CONSTRAINT users_role_check CHECK (role IN ('employee','specialist')
        OR (role IN ('admin','auditor') AND NOT active));

DROP FUNCTION replace_approved_chunks(uuid,uuid,jsonb);
DROP FUNCTION set_draft_claims(uuid,uuid,jsonb);
DROP FUNCTION retire_superseded_index(uuid,text,text,text);
REVOKE INSERT ON documents, policy_versions FROM filter_api;
REVOKE UPDATE (active) ON policy_versions FROM filter_api;
REVOKE UPDATE (manifest,manifest_version,manifest_hash,updated_at) ON sources FROM filter_api;
COMMIT;
