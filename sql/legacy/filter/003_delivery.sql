BEGIN;
SET LOCAL ROLE migration_owner;
ALTER TABLE outbox ADD COLUMN cycle_start integer NOT NULL DEFAULT 0;
CREATE INDEX expired_lease ON outbox(lease_until) WHERE state='sending';

CREATE FUNCTION claim_delivery() RETURNS SETOF outbox LANGUAGE plpgsql AS $$
DECLARE
    job outbox;
    started timestamptz;
BEGIN
    SELECT * INTO job FROM outbox
      WHERE (state='pending' AND next_attempt_at<=clock_timestamp())
         OR (state='sending' AND lease_until<=clock_timestamp())
      ORDER BY coalesce(lease_until,next_attempt_at),event_id
      LIMIT 1 FOR UPDATE SKIP LOCKED;
    IF NOT FOUND THEN RETURN; END IF;
    started := clock_timestamp();
    IF job.state='sending' THEN
        UPDATE calls SET finished_at=started,outcome='lease_expired'
          WHERE event_id=job.event_id AND attempt_no=job.attempt_count;
        IF job.attempt_count-job.cycle_start>=2 THEN
            UPDATE outbox SET state='failed',lease_token=NULL,lease_until=NULL,last_error='lease_expired'
              WHERE event_id=job.event_id;
            RETURN;
        END IF;
    END IF;
    UPDATE outbox SET state='sending',lease_token=gen_random_uuid(),lease_until=started+interval '15 seconds',
        next_attempt_at=NULL,attempt_count=attempt_count+1 WHERE event_id=job.event_id RETURNING * INTO job;
    INSERT INTO calls(call_id,event_id,attempt_no,started_at,outcome)
        VALUES(gen_random_uuid(),job.event_id,job.attempt_count,started,'started');
    RETURN NEXT job;
END;
$$;

CREATE FUNCTION finish_delivery(p_id uuid,p_lease uuid,p_attempt integer,p_result text,p_http integer)
RETURNS boolean LANGUAGE plpgsql AS $$
DECLARE
    job outbox;
    next_state text;
    finished timestamptz;
BEGIN
    IF p_result IS NULL OR p_result NOT IN ('ack_verified','temporary_error','permanent_error','invalid_ack') THEN
        RAISE EXCEPTION 'invalid_outcome';
    END IF;
    SELECT * INTO job FROM outbox WHERE event_id=p_id AND state='sending'
        AND lease_token=p_lease AND attempt_count=p_attempt FOR UPDATE;
    finished := clock_timestamp();
    IF NOT FOUND OR job.lease_until<=finished THEN RETURN false; END IF;
    next_state := CASE WHEN p_result='ack_verified' THEN 'delivered'
        WHEN p_result='temporary_error' AND job.attempt_count-job.cycle_start<2 THEN 'pending'
        ELSE 'failed' END;
    UPDATE outbox SET state=next_state,lease_token=NULL,lease_until=NULL,
        next_attempt_at=CASE WHEN next_state='pending' THEN finished+interval '1 second' END,
        delivered_at=CASE WHEN next_state='delivered' THEN finished END,
        last_error=CASE WHEN next_state<>'delivered' THEN p_result END WHERE event_id=p_id;
    UPDATE calls SET finished_at=finished,outcome=p_result,http_status=p_http
        WHERE event_id=p_id AND attempt_no=p_attempt;
    IF next_state='failed' THEN
        INSERT INTO audit_events VALUES(gen_random_uuid(),finished,NULL,'delivery_failed',p_id::text,p_result);
    END IF;
    RETURN true;
END;
$$;
REVOKE ALL ON FUNCTION claim_delivery(),finish_delivery(uuid,uuid,integer,text,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION claim_delivery(),finish_delivery(uuid,uuid,integer,text,integer) TO filter_worker;
COMMIT;
