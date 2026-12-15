BEGIN;
-- Блокировка источника общая с публикацией manifest.
CREATE FUNCTION set_draft_claims(actor uuid, target uuid, selected jsonb)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NOT EXISTS (SELECT FROM public.users WHERE user_id=actor AND active AND role='admin')
       OR selected IS NULL OR jsonb_array_length(selected) NOT BETWEEN 1 AND 64 THEN
        RETURN false;
    END IF;
    PERFORM 1 FROM public.documents d JOIN public.sources s USING(source_id)
    WHERE d.document_version_id=target AND s.active
      AND jsonb_typeof(s.manifest->'documents')='array'
      AND NOT EXISTS (SELECT FROM jsonb_array_elements(s.manifest->'documents') e
          WHERE e->>'document_id'=d.document_id AND e->>'version_id'=d.version_id)
    FOR UPDATE OF s, d;
    IF NOT FOUND THEN
        RETURN false;
    END IF;
    UPDATE public.documents SET claims=selected WHERE document_version_id=target;
    RETURN FOUND;
END;
$$;
REVOKE ALL ON FUNCTION set_draft_claims(uuid,uuid,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION set_draft_claims(uuid,uuid,jsonb) TO filter_api;
COMMIT;
