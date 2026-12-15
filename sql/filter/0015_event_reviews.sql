BEGIN;
-- До назначения ответственного строка отсутствует. Уровень хранится только в событии.
CREATE TABLE event_reviews (
    event_id uuid PRIMARY KEY REFERENCES security_events(event_id),
    specialist_id uuid NOT NULL REFERENCES users(user_id),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    closed_at timestamptz,
    result text CHECK (result IN ('confirmed','dismissed','inconclusive')),
    comment text CHECK (length(btrim(comment)) BETWEEN 1 AND 500),
    CHECK ((closed_at IS NULL AND result IS NULL AND comment IS NULL)
        OR (closed_at IS NOT NULL AND result IS NOT NULL AND comment IS NOT NULL))
);
GRANT SELECT, INSERT (event_id, specialist_id), UPDATE (closed_at, result, comment)
    ON event_reviews TO filter_api;
COMMIT;
