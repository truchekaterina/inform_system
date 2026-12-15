BEGIN;
-- Без прав на изменение оригиналов, активацию источников или запись графа.
GRANT INSERT ON documents TO filter_api;
GRANT UPDATE (manifest,manifest_version,manifest_hash,updated_at) ON sources TO filter_api;
-- Прямые INSERT/DELETE для filter_api по-прежнему запрещены.
CREATE FUNCTION replace_approved_chunks(actor uuid, target uuid, parts jsonb)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    original text;
BEGIN
    IF NOT EXISTS (SELECT FROM public.users WHERE user_id=actor AND active AND role='admin')
       OR jsonb_array_length(parts) IS NULL OR jsonb_array_length(parts)=0 THEN
        RAISE EXCEPTION 'invalid_index_request';
    END IF;
    SELECT d.body INTO STRICT original
    FROM public.documents d JOIN public.sources s USING(source_id)
    WHERE d.document_version_id=target AND s.active
      AND d.claimed_hash=encode(sha256(convert_to(d.body,'UTF8')),'hex')
      AND EXISTS (SELECT FROM jsonb_array_elements(s.manifest->'documents') e
          WHERE e->>'document_id'=d.document_id AND e->>'version_id'=d.version_id
            AND e->>'state'='active' AND e->>'content_sha256'=d.claimed_hash
            AND e->'claims'=d.claims AND (e->>'valid_from')::timestamptz<=now()
            AND ((e->>'valid_to') IS NULL OR now()<(e->>'valid_to')::timestamptz))
    FOR SHARE OF s;
    DELETE FROM public.document_chunks WHERE document_version_id=target;
    -- Берём подстроки из оригинала. Ошибка хеша или вектора откатывает замену.
    INSERT INTO public.document_chunks(chunk_id,document_version_id,ordinal,start_char,end_char,
                                       body,chunk_hash,embedding,model_id,model_revision)
    SELECT (p->>0)::uuid,target,(p->>1)::integer,(p->>2)::integer,(p->>3)::integer,
           substr(original,(p->>2)::integer+1,(p->>3)::integer-(p->>2)::integer),
           p->>4,(p->>5)::public.vector,p->>6,p->>7
    FROM jsonb_array_elements(parts) p;
END;
$$;
REVOKE ALL ON FUNCTION replace_approved_chunks(uuid,uuid,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION replace_approved_chunks(uuid,uuid,jsonb) TO filter_api;
COMMIT;
