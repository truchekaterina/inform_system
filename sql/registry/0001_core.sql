-- registry_db, миграция 0001: карточки и подтверждения приёма.
BEGIN;

REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO registry_service;

CREATE TABLE cards (
    event_id uuid PRIMARY KEY,
    request_id uuid NOT NULL UNIQUE,
    user_id uuid NOT NULL,
    topic_id text,
    policy_version_id uuid,
    created_at timestamptz NOT NULL,
    received_at timestamptz NOT NULL,
    stage text NOT NULL CHECK (stage IN ('search','provenance','knowledge','phrase','output','system')),
    reason_code text NOT NULL CHECK (reason_code IN (
        'no_context','source_unknown','source_disabled','source_invalid_version',
        'source_integrity_error','knowledge_conflict','knowledge_unverifiable',
        'output_blocked','technical_error','danger_phrase','topic_burst')),
    level text,
    payload_hash text NOT NULL CHECK (payload_hash ~ '^[0-9a-f]{64}$'),
    card jsonb NOT NULL CHECK (jsonb_typeof(card) = 'object'),
    CONSTRAINT cards_reason_level CHECK (
        (reason_code = 'danger_phrase' AND level = 'L3')
        OR (reason_code = 'topic_burst' AND level = 'L4')
        OR (reason_code NOT IN ('danger_phrase','topic_burst') AND level IS NULL)),
    CONSTRAINT cards_json_consistent CHECK (
        card->>'event_id' = event_id::text
        AND card->>'request_id' = request_id::text
        AND card->>'reason_code' = reason_code)
);
CREATE INDEX cards_time ON cards(created_at DESC, event_id DESC);
CREATE INDEX cards_user_topic ON cards(user_id, topic_id, created_at DESC);
CREATE INDEX cards_reason ON cards(reason_code, created_at DESC);

CREATE TABLE deliveries (
    event_id uuid PRIMARY KEY REFERENCES cards(event_id),
    accepted_at timestamptz NOT NULL,
    accepted_attempt integer NOT NULL CHECK (accepted_attempt > 0)
);

GRANT SELECT, INSERT ON cards, deliveries TO registry_service;
REVOKE UPDATE, DELETE, TRUNCATE ON cards, deliveries FROM registry_service;

COMMIT;