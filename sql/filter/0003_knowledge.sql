-- filter_db, миграция 0003: структурированные факты графа и активная версия среза.
BEGIN;

CREATE TABLE knowledge_facts (
    fact_id uuid PRIMARY KEY,
    graph_version uuid NOT NULL,
    subject text NOT NULL CHECK (length(subject) BETWEEN 1 AND 64),
    predicate text NOT NULL CHECK (predicate ~ '^[a-z0-9_]{1,64}$'),
    object jsonb NOT NULL,
    datatype text NOT NULL CHECK (datatype IN ('integer','string','boolean')),
    unit text,
    scope text NOT NULL CHECK (length(scope) BETWEEN 1 AND 64),
    valid_from timestamptz NOT NULL,
    valid_to timestamptz,
    source_id text NOT NULL,
    document_version_id uuid NOT NULL,
    immutable_version text NOT NULL,
    CHECK (valid_to IS NULL OR valid_to > valid_from)
);

CREATE INDEX facts_snapshot ON knowledge_facts(graph_version, subject, scope, predicate);
CREATE INDEX facts_validity ON knowledge_facts(graph_version, valid_from, valid_to);

-- Служебная таблица на одну строку: активный срез графа переключается атомарно с загрузкой фактов.
CREATE TABLE graph_meta (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    graph_version uuid NOT NULL,
    updated_at timestamptz NOT NULL
);

COMMIT;