-- Права на прямое удаление фрагментов по-прежнему остаются у оператора.
CREATE FUNCTION retire_superseded_index(actor uuid, src text, doc text, revision text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    target uuid;
BEGIN
    IF NOT EXISTS (SELECT FROM public.users WHERE user_id=actor AND active AND role='admin') THEN
        RAISE EXCEPTION 'admin_required';
    END IF;
    SELECT d.document_version_id INTO STRICT target
    FROM public.documents d JOIN public.sources s USING(source_id)
    WHERE d.source_id=src AND d.document_id=doc AND d.version_id=revision AND s.active
      AND EXISTS (SELECT FROM jsonb_array_elements(s.manifest->'documents') e
          WHERE e->>'document_id'=doc AND e->>'version_id'=revision
            AND e->>'state'='superseded' AND e->>'content_sha256'=d.claimed_hash)
    FOR SHARE OF s;
    DELETE FROM public.document_chunks WHERE document_version_id=target;
END;
$$;
REVOKE ALL ON FUNCTION retire_superseded_index(uuid,text,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION retire_superseded_index(uuid,text,text,text) TO filter_api;
