BEGIN;
SET LOCAL ROLE migration_owner;

-- Входные тексты уже прошли минимизацию. Время определяется после блокировки.
CREATE FUNCTION record_refusal(p_event uuid, p_request uuid, p_user uuid, p_topic text,
    p_version uuid, p_question text, p_phrase text, p_excerpt text)
RETURNS timestamptz LANGUAGE plpgsql SECURITY INVOKER AS $$
DECLARE
    occurred timestamptz;
    threshold integer;
    window_seconds integer;
    previous_count bigint;
    severity text := 'L3';
    reason text := 'danger_phrase';
    history jsonb := '[]';
BEGIN
    IF length(p_question) > 4096 OR length(p_phrase) > 256 OR length(p_excerpt) > 512 THEN
        RAISE EXCEPTION 'snapshot_size';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_user::text || '/' || p_topic, 0));
    occurred := clock_timestamp();
    SELECT n,t_seconds INTO STRICT threshold,window_seconds FROM rule_versions WHERE version_id=p_version;
    SELECT count(*) INTO previous_count FROM refusal_events
      WHERE user_id=p_user AND topic_id=p_topic AND created_at <= occurred
        AND created_at > occurred - make_interval(secs => window_seconds);
    IF previous_count + 1 >= threshold THEN
        severity := 'L4';
        reason := 'topic_burst';
        WITH recent AS (
            SELECT event_id,created_at,jsonb_build_object('prior_event_id',event_id,
                'occurred_at',to_char(created_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
                'phrase',phrase,'excerpt',excerpt) AS snapshot
            FROM refusal_events WHERE user_id=p_user AND topic_id=p_topic AND created_at <= occurred
              AND created_at > occurred - make_interval(secs => window_seconds)
            ORDER BY created_at DESC,event_id DESC LIMIT 1000
        ), sized AS (
            SELECT *,sum(octet_length(convert_to(snapshot::text,'UTF8'))+2)
                OVER (ORDER BY created_at DESC,event_id DESC) AS bytes FROM recent
        )
        SELECT coalesce(jsonb_agg(snapshot ORDER BY created_at,event_id),'[]') INTO history
          FROM sized WHERE bytes <= 1900000;
    END IF;
    INSERT INTO turns VALUES(p_request,p_user,p_topic,p_version,occurred,p_question,'ответ отклонён','blocked');
    INSERT INTO refusal_events VALUES(p_event,p_request,p_user,p_topic,p_version,occurred,
        p_question,p_phrase,p_excerpt,severity,reason,history,
        severity='L4' AND jsonb_array_length(history)<previous_count);
    INSERT INTO outbox(event_id,next_attempt_at) VALUES(p_event,occurred);
    RETURN occurred;
END;
$$;
REVOKE ALL ON FUNCTION record_refusal(uuid,uuid,uuid,text,uuid,text,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION record_refusal(uuid,uuid,uuid,text,uuid,text,text,text) TO filter_api;
COMMIT;
