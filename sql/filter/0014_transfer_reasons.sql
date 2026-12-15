BEGIN;
-- Расширяем справочник без изменения ранее зарегистрированных событий.
ALTER TABLE security_events
    DROP CONSTRAINT security_events_reason_code_check,
    DROP CONSTRAINT security_events_stage_check,
    DROP CONSTRAINT se_reason_level,
    ADD CONSTRAINT security_events_stage_check CHECK (stage IN
        ('search','provenance','knowledge','phrase','output','system','transfer')),
    ADD CONSTRAINT security_events_reason_code_check CHECK (reason_code IN (
        'no_context','source_unknown','source_disabled','source_invalid_version',
        'source_integrity_error','knowledge_conflict','knowledge_unverifiable',
        'output_blocked','technical_error','danger_phrase','topic_burst',
        'transfer_sensitive','transfer_burst','transfer_denied')),
    ADD CONSTRAINT se_reason_level CHECK (CASE
        WHEN reason_code IN ('danger_phrase','transfer_sensitive') THEN level IS NOT DISTINCT FROM 'L3'
        WHEN reason_code IN ('topic_burst','transfer_burst') THEN level IS NOT DISTINCT FROM 'L4'
        ELSE level IS NULL END),
    ADD CONSTRAINT transfer_stage CHECK ((stage='transfer') =
        (reason_code IN ('transfer_sensitive','transfer_burst','transfer_denied')));
COMMIT;
