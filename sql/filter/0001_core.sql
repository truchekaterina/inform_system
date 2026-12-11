-- filter_db, миграция 0001: пользователи, сессии, темы, версии политики.
BEGIN;

CREATE TABLE users (
    user_id uuid PRIMARY KEY,
    login text NOT NULL UNIQUE CHECK (login ~ '^[a-z0-9._-]{3,64}$'),
    role text NOT NULL CHECK (role IN ('employee','specialist','auditor','admin')),
    password_hash text NOT NULL CHECK (password_hash LIKE '$argon2id$%'),
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL
);

CREATE TABLE sessions (
    session_id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES users(user_id),
    token_hash text NOT NULL UNIQUE CHECK (token_hash ~ '^[0-9a-f]{64}$'),
    csrf_token_hash text NOT NULL CHECK (csrf_token_hash ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    CHECK (expires_at > created_at)
);
CREATE INDEX sessions_user ON sessions(user_id);

CREATE TABLE topics (
    topic_id text PRIMARY KEY CHECK (topic_id ~ '^[a-z0-9_-]{1,64}$'),
    name text NOT NULL,
    keywords jsonb NOT NULL DEFAULT '[]'::jsonb
        CHECK (jsonb_typeof(keywords) = 'array' AND jsonb_array_length(keywords) <= 200),
    priority integer NOT NULL DEFAULT 0,
    active boolean NOT NULL DEFAULT true
);

CREATE TABLE policy_versions (
    version_id uuid PRIMARY KEY,
    created_by uuid REFERENCES users(user_id),
    created_at timestamptz NOT NULL,
    phrases jsonb NOT NULL CHECK (jsonb_typeof(phrases) = 'array'
        AND jsonb_array_length(phrases) BETWEEN 1 AND 100),
    output_markers jsonb NOT NULL CHECK (jsonb_typeof(output_markers) = 'array'
        AND jsonb_array_length(output_markers) BETWEEN 1 AND 100),
    n integer NOT NULL CHECK (n BETWEEN 2 AND 100),
    t_seconds integer NOT NULL CHECK (t_seconds BETWEEN 1 AND 86400),
    predicate_specs jsonb NOT NULL CHECK (jsonb_typeof(predicate_specs) = 'object'),
    content_hash text NOT NULL CHECK (content_hash ~ '^[0-9a-f]{64}$'),
    active boolean NOT NULL DEFAULT false
);
CREATE UNIQUE INDEX one_active_policy ON policy_versions ((active)) WHERE active;

COMMIT;