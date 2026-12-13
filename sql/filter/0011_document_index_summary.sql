BEGIN;

-- API видит сводку версии, без прямого доступа к времени записи отдельных фрагментов.
CREATE VIEW document_index_summary AS
SELECT document_version_id, count(*) AS chunk_count, max(indexed_at) AS vectorized_at,
       min(model_id) AS model_id, min(model_revision) AS model_revision,
       min(vector_dims(embedding)) AS dimensions,
       count(DISTINCT (model_id, model_revision)) = 1 AND min(ordinal) = 0
           AND max(ordinal) + 1 = count(*) AS consistent
FROM document_chunks GROUP BY document_version_id;
GRANT SELECT ON document_index_summary TO filter_api, filter_operator;

COMMIT;
