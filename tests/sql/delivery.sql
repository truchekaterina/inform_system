BEGIN;
INSERT INTO users VALUES ('00000000-0000-4000-8000-000000000001','fixture','employee','fixture',true);
INSERT INTO topics VALUES ('fixture','Тест');
INSERT INTO rule_versions VALUES ('00000000-0000-4000-8000-000000000002',now(),
 '00000000-0000-4000-8000-000000000001','["пример"]',3,60,true);
SET LOCAL ROLE filter_api;
SELECT record_refusal(gen_random_uuid(),gen_random_uuid(),'00000000-0000-4000-8000-000000000001','fixture',
 '00000000-0000-4000-8000-000000000002','Вопрос','пример','Фрагмент');
SET LOCAL ROLE filter_worker;
DO $$
DECLARE
    job outbox;
BEGIN
    SELECT * INTO STRICT job FROM claim_delivery();
    IF finish_delivery(job.event_id,gen_random_uuid(),1,'ack_verified',201) THEN
        RAISE EXCEPTION 'accepted stale lease';
    END IF;
    IF EXISTS(SELECT FROM claim_delivery()) OR
       NOT finish_delivery(job.event_id,job.lease_token,1,'ack_verified',201) THEN
        RAISE EXCEPTION 'lease failure';
    END IF;
    IF EXISTS(SELECT FROM claim_delivery()) OR NOT EXISTS(
        SELECT FROM outbox WHERE event_id=job.event_id AND state='delivered') THEN
        RAISE EXCEPTION 'invalid terminal state';
    END IF;
END;
$$;
ROLLBACK;
