BEGIN;
SET LOCAL ROLE migration_owner;
CREATE TABLE mfa_factors(user_id uuid PRIMARY KEY REFERENCES users, encrypted_secret bytea NOT NULL,
    last_step bigint NOT NULL DEFAULT -1);
CREATE TABLE mfa_challenges(challenge_hash text PRIMARY KEY, user_id uuid NOT NULL REFERENCES users,
    purpose text NOT NULL CHECK(purpose='login'),expires_at timestamptz NOT NULL);
CREATE INDEX challenge_expiry ON mfa_challenges(expires_at);
GRANT SELECT ON mfa_challenges,mfa_factors TO filter_api;
GRANT INSERT,DELETE ON mfa_challenges TO filter_api;
GRANT UPDATE(last_step) ON mfa_factors TO filter_api;
CREATE FUNCTION consume_mfa(challenge text,actor uuid,step bigint,session_token_hash text)
RETURNS boolean LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM mfa_challenges WHERE challenge_hash=challenge AND user_id=actor
        AND purpose='login' AND expires_at>clock_timestamp();
    IF NOT FOUND THEN RETURN false; END IF;
    UPDATE mfa_factors SET last_step=step WHERE user_id=actor AND last_step<step
        AND EXISTS(SELECT FROM users WHERE user_id=actor AND active);
    IF NOT FOUND THEN RETURN false; END IF;
    INSERT INTO sessions VALUES(gen_random_uuid(),actor,session_token_hash,
        clock_timestamp()+interval '8 hours',NULL);
    RETURN true;
END;
$$;
REVOKE ALL ON FUNCTION consume_mfa(text,uuid,bigint,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION consume_mfa(text,uuid,bigint,text) TO filter_api;
COMMIT;
