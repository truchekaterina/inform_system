BEGIN;
CREATE TABLE worker_heartbeat (
    singleton boolean PRIMARY KEY CHECK (singleton),
    last_seen timestamptz
);
INSERT INTO worker_heartbeat (singleton) VALUES (true);
GRANT SELECT ON worker_heartbeat TO filter_api, filter_worker;
GRANT UPDATE (last_seen) ON worker_heartbeat TO filter_worker;
COMMIT;
