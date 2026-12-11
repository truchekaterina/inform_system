-- filter_db, миграция 0002: доверенный manifest источников и поисковый корпус.
BEGIN;

CREATE TABLE sources (
    source_id text PRIMARY KEY CHECK (source_id ~ '^[a-z0-9._-]{1,64}$'),
    name text NOT NULL,
    active boolean NOT NULL DEFAULT true,
    manifest jsonb NOT NULL CHECK (jsonb_typeof(manifest) = 'object'),
    manifest_version uuid NOT NULL,
    updated_at timestamptz NOT NULL,
    manifest_hash text NOT NULL CHECK (manifest_hash ~ '^[0-9a-f]{64}$')
);

CREATE TABLE documents (
    document_version_id uuid PRIMARY KEY,
    document_id text NOT NULL CHECK (document_id ~ '^[a-z0-9._-]{1,64}$'),
    version_id text NOT NULL CHECK (version_id ~ '^[a-z0-9._-]{1,32}$'),
    source_id text NOT NULL CHECK (source_id ~ '^[a-z0-9._-]{1,64}$'),
    topic_id text NOT NULL REFERENCES topics(topic_id),
    title text NOT NULL CHECK (octet_length(title) <= 512),
    body text NOT NULL CHECK (octet_length(body) BETWEEN 1 AND 16384),
    claims jsonb NOT NULL CHECK (jsonb_typeof(claims) = 'array'),
    claimed_hash text NOT NULL CHECK (claimed_hash ~ '^[0-9a-f]{64}$'),
    indexed_at timestamptz NOT NULL,
    UNIQUE (document_id, version_id, source_id)
);

CREATE INDEX documents_fts ON documents USING gin (to_tsvector('russian', title || ' ' || body));
CREATE INDEX documents_topic ON documents(topic_id);
CREATE INDEX documents_source ON documents(source_id);

COMMIT;