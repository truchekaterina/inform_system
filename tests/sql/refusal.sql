-- Запуск владельцем в отдельной тестовой filter_db. Все данные откатываются.
BEGIN;
INSERT INTO users VALUES ('00000000-0000-4000-8000-000000000001','fixture','employee','fixture',true);
INSERT INTO topics VALUES ('fixture','Тест');
INSERT INTO rule_versions VALUES ('00000000-0000-4000-8000-000000000002',now(),
 '00000000-0000-4000-8000-000000000001','["пример"]',3,60,true);
SET LOCAL ROLE filter_api;
DO $$
DECLARE
    event uuid;
    card refusal_events;
BEGIN
    FOR i IN 1..4 LOOP
        event := gen_random_uuid();
        PERFORM record_refusal(event,gen_random_uuid(),'00000000-0000-4000-8000-000000000001','fixture',
            '00000000-0000-4000-8000-000000000002','Вопрос','пример','Фрагмент');
        SELECT * INTO STRICT card FROM refusal_events WHERE event_id=event;
        IF card.level <> (CASE WHEN i<3 THEN 'L3' ELSE 'L4' END)
           OR jsonb_array_length(card.prior_events) <> (CASE WHEN i<3 THEN 0 ELSE i-1 END)
           OR NOT EXISTS(SELECT FROM outbox WHERE event_id=event AND state='pending') THEN
            RAISE EXCEPTION 'invalid refusal';
        END IF;
    END LOOP;
END;
$$;
ROLLBACK;
