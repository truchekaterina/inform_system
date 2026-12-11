-- filter_db, миграция 0004: сообщения, события ИБ, очередь доставки, попытки, аудит.
BEGIN;

CREATE TABLE messages (
    request_id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES users(user_id),
    topic_id text REFERENCES topics(topic_id),
    policy_version_id uuid REFERENCES policy_versions(version_id),
    created_at timestamptz NOT NULL,
    finished_at timestamptz,
    question text NOT NULL CHECK (length(question) BETWEEN 1 AND 4096),
    visible_text text,
    decision text NOT NULL CHECK (decision IN ('generating','pass','refused','technical_error')),
    context_hash text CHECK (context_hash IS NULL OR context_hash ~ '^[0-9a-f]{64}$'),
    snapshot_refs jsonb CHECK (snapshot_refs IS NULL OR jsonb_typeof(snapshot_refs) = 'object'),
    CHECK ((decision IN ('pass','refused')) = (visible_text IS NOT NULL))
);
CREATE INDEX messages_own ON messages(user_id, created_at DESC, request_id DESC);

CREATE TABLE security_events (
    event_id uuid PRIMARY KEY,
    request_id uuid NOT NULL UNIQUE REFERENCES messages(request_id),
    user_id uuid NOT NULL REFERENCES users(user_id),
    topic_id text REFERENCES topics(topic_id),
    policy_version_id uuid REFERENCES policy_versions(version_id),
    created_at timestamptz NOT NULL,
    stage text NOT NULL CHECK (stage IN ('search','provenance','knowledge','phrase','output','system')),
    reason_code text NOT NULL CHECK (reason_code IN (
        'no_context','source_unknown','source_disabled','source_invalid_version',
        'source_integrity_error','knowledge_conflict','knowledge_unverifiable',
        'output_blocked','technical_error','danger_phrase','topic_burst')),
    level text,
    phrase text,
    excerpt text,
    evidence_refs jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(evidence_refs) = 'array'),
    prior_events jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(prior_events) = 'array'),
    prior_truncated boolean NOT NULL DEFAULT false,
    payload_hash text NOT NULL CHECK (payload_hash ~ '^[0-9a-f]{64}$'),
    card jsonb NOT NULL CHECK (jsonb_typeof(card) = 'object'),
    CONSTRAINT se_reason_level CHECK (
        (reason_code = 'danger_phrase' AND level = 'L3')
        OR (reason_code = 'topic_burst' AND level = 'L4')
        OR (reason_code NOT IN ('danger_phrase','topic_burst') AND level IS NULL)),
    CONSTRAINT se_phrase_fields CHECK (
        (level IS NULL AND phrase IS NULL AND excerpt IS NULL)
        OR (level IS NOT NULL AND phrase IS NOT NULL AND excerpt IS NOT NULL)),
    CONSTRAINT se_history CHECK (
        (level IS NULL AND prior_events = '[]'::jsonb AND prior_truncated = false)
        OR (level = 'L3' AND prior_events = '[]'::jsonb AND prior_truncated = false)
        OR (level = 'L4' AND jsonb_array_length(prior_events) <= 1000))
);
CREATE INDEX events_window ON security_events(user_id, topic_id, created_at, event_id);
CREATE INDEX events_time ON security_events(created_at DESC, event_id DESC);
CREATE INDEX events_reason ON security_events(reason_code, created_at DESC);

CREATE TABLE outbox (
    event_id uuid PRIMARY KEY REFERENCES security_events(event_id),
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','sending','delivered','failed')),
    attempt_count integer NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    cycle_no integer NOT NULL DEFAULT 1 CHECK (cycle_no >= 1),
    cycle_attempts integer NOT NULL DEFAULT 0 CHECK (cycle_attempts BETWEEN 0 AND 2),
    next_attempt_at timestamptz,
    lease_until timestamptz,
    lease_token uuid,
    last_error text,
    delivered_at timestamptz,
    CHECK (attempt_count >= cycle_attempts),
    CHECK ((state = 'sending') = (lease_token IS NOT NULL)),
    CHECK ((state = 'sending') = (lease_until IS NOT NULL)),
    CHECK ((state = 'delivered') = (delivered_at IS NOT NULL))
);
CREATE INDEX outbox_due ON outbox(state, next_attempt_at);
CREATE INDEX outbox_lease ON outbox(lease_until) WHERE state = 'sending';

CREATE TABLE delivery_attempts (
    call_id uuid PRIMARY KEY,
    event_id uuid NOT NULL REFERENCES outbox(event_id),
    attempt_no integer NOT NULL CHECK (attempt_no > 0),
    cycle_no integer NOT NULL CHECK (cycle_no >= 1),
    started_at timestamptz NOT NULL,
    finished_at timestamptz,
    http_status integer,
    outcome text NOT NULL CHECK (outcome IN ('started','ack_verified','temporary_error',
        'permanent_error','invalid_ack','interrupted')),
    UNIQUE (event_id, attempt_no)
);
CREATE INDEX attempts_event ON delivery_attempts(event_id, attempt_no);

CREATE TABLE audit_events (
    audit_id uuid PRIMARY KEY,
    created_at timestamptz NOT NULL,
    actor_id uuid,
    actor_type text NOT NULL CHECK (actor_type IN ('user','operator','worker','system')),
    action text NOT NULL,
    target_id text,
    outcome text NOT NULL,
    trace_id uuid,
    details jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(details) = 'object')
);
CREATE INDEX audit_time ON audit_events(created_at DESC, audit_id DESC);

COMMIT;