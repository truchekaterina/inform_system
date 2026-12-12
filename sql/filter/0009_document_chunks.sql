BEGIN;

-- Расширение предварительно устанавливает postgres при provision.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE document_chunks (
    chunk_id uuid PRIMARY KEY,
    document_version_id uuid NOT NULL REFERENCES documents(document_version_id),
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    start_char integer NOT NULL CHECK (start_char >= 0),
    end_char integer NOT NULL CHECK (end_char > start_char),
    body text NOT NULL CHECK (length(body) = end_char - start_char),
    chunk_hash text NOT NULL CHECK (chunk_hash = encode(sha256(convert_to(body,'UTF8')), 'hex')),
    embedding vector(384) NOT NULL CHECK (abs(vector_norm(embedding) - 1) < 0.0001),
    model_id text NOT NULL CHECK (model_id <> ''),
    model_revision text NOT NULL CHECK (model_revision ~ '^[0-9a-f]{40}$'),
    indexed_at timestamptz NOT NULL DEFAULT transaction_timestamp(),
    UNIQUE (document_version_id, ordinal)
);

GRANT SELECT, INSERT, DELETE ON document_chunks TO filter_operator;
COMMIT;
