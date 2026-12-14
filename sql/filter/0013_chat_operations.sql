BEGIN;
-- Старые обращения остаются без ключа. Текст до маскирования не сохраняется.
CREATE TABLE chat_operations (
    user_id uuid NOT NULL REFERENCES users(user_id),
    operation_key uuid NOT NULL,
    request_id uuid NOT NULL UNIQUE,
    fingerprint bytea NOT NULL CHECK (octet_length(fingerprint) = 32),
    PRIMARY KEY (user_id, operation_key)
);
GRANT INSERT, SELECT ON chat_operations TO filter_api;
COMMIT;
