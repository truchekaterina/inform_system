BEGIN;

REVOKE ALL ON document_chunks FROM filter_api;
GRANT SELECT (chunk_id, document_version_id, ordinal, start_char, end_char,
              body, chunk_hash, embedding, model_id, model_revision)
    ON document_chunks TO filter_api;

COMMIT;
