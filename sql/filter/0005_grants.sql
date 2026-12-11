-- filter_db, миграция 0005: права прикладных ролей. Секреты ролей задаёт scripts/bootstrap.py.
BEGIN;

REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO filter_api, filter_worker, filter_operator;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;

-- filter_api: чтение снимков, запись сообщений/событий/очереди/аудита, ограниченные обновления.
GRANT SELECT ON users, sessions, topics, policy_versions, sources, documents, knowledge_facts,
    graph_meta, messages, security_events, outbox, delivery_attempts, audit_events TO filter_api;
GRANT INSERT ON sessions, messages, security_events, outbox, audit_events, policy_versions TO filter_api;
GRANT UPDATE (revoked_at) ON sessions TO filter_api;
GRANT UPDATE (decision, visible_text, finished_at, context_hash, topic_id, policy_version_id,
    snapshot_refs) ON messages TO filter_api;
GRANT UPDATE (active) ON policy_versions TO filter_api;

-- filter_worker: очередь и попытки, без доступа к текстам сообщений.
GRANT SELECT ON security_events, outbox, delivery_attempts, audit_events TO filter_worker;
GRANT UPDATE (state, attempt_count, cycle_no, cycle_attempts, next_attempt_at, lease_until,
    lease_token, last_error, delivered_at) ON outbox TO filter_worker;
GRANT INSERT ON delivery_attempts TO filter_worker;
GRANT UPDATE (finished_at, http_status, outcome) ON delivery_attempts TO filter_worker;
GRANT INSERT ON audit_events TO filter_worker;

-- filter_operator: импорт, пользователи, retry, резервное копирование.
GRANT SELECT ON ALL TABLES IN SCHEMA public TO filter_operator;
GRANT INSERT ON users, topics, documents, sources, knowledge_facts, policy_versions,
    graph_meta, audit_events TO filter_operator;
GRANT UPDATE (active, password_hash, role) ON users TO filter_operator;
GRANT UPDATE (name, keywords, priority, active) ON topics TO filter_operator;
GRANT UPDATE (active, manifest, manifest_version, updated_at, manifest_hash) ON sources TO filter_operator;
GRANT UPDATE (graph_version, updated_at) ON graph_meta TO filter_operator;
GRANT UPDATE (state, cycle_no, cycle_attempts, next_attempt_at, last_error) ON outbox TO filter_operator;

-- История и аудит неизменяемы для прикладных ролей.
REVOKE DELETE ON ALL TABLES IN SCHEMA public FROM filter_api, filter_worker, filter_operator;
REVOKE UPDATE ON security_events, audit_events FROM filter_api, filter_worker, filter_operator;

COMMIT;