BEGIN;

ALTER TABLE public.tailor_jobs DROP CONSTRAINT tailor_jobs_state_check;
ALTER TABLE public.tailor_jobs ADD COLUMN approved_edits jsonb,
    ADD COLUMN approved_edits_expires_at timestamptz,
    ADD CONSTRAINT tailor_jobs_state_check
    CHECK (state IN ('claimed', 'held', 'dispatched', 'ready', 'failed', 'expired'));

UPDATE public.tailor_jobs SET state = 'expired', verified_result = NULL, result_expires_at = NULL
WHERE state = 'ready' AND (verified_result IS NULL OR result_expires_at IS NULL
    OR result_expires_at <= clock_timestamp());

ALTER TABLE public.tailor_jobs ADD CONSTRAINT tailor_ready_has_result
    CHECK (state <> 'ready' OR (verified_result IS NOT NULL AND result_expires_at IS NOT NULL));

CREATE OR REPLACE FUNCTION public.claim_tailor_job(p_owner uuid, p_content_key text,
                                        p_idempotency_key text, p_payload_digest text)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = ''
AS $$
DECLARE
    job public.tailor_jobs%ROWTYPE;
    request public.tailor_idempotency%ROWTYPE;
    inserted integer;
BEGIN
    -- Claim and idempotency writes for this owner are short, serialized transactions.
    PERFORM pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(p_owner::text, 0));
    IF p_idempotency_key IS NOT NULL THEN
        SELECT * INTO request FROM public.tailor_idempotency
        WHERE owner_id = p_owner AND request_key = p_idempotency_key;
        IF FOUND AND (request.payload_digest <> p_payload_digest OR NOT EXISTS (
            SELECT 1 FROM public.tailor_jobs WHERE id = request.job_id AND owner_id = p_owner
                AND content_key = p_content_key
        )) THEN
            RETURN jsonb_build_object('status', 'conflict');
        END IF;
    END IF;

    INSERT INTO public.tailor_jobs (owner_id, content_key, lease_until)
    VALUES (p_owner, p_content_key, clock_timestamp() + interval '20 minutes')
    ON CONFLICT (owner_id, content_key) DO NOTHING;
    GET DIAGNOSTICS inserted = ROW_COUNT;

    SELECT * INTO job FROM public.tailor_jobs
    WHERE owner_id = p_owner AND content_key = p_content_key FOR UPDATE;
    IF request.job_id IS NOT NULL AND request.job_id <> job.id THEN
        RETURN jsonb_build_object('status', 'conflict');
    END IF;
    IF p_idempotency_key IS NOT NULL THEN
        INSERT INTO public.tailor_idempotency VALUES
            (p_owner, p_idempotency_key, p_payload_digest, job.id)
        ON CONFLICT (owner_id, request_key) DO NOTHING;
    END IF;

    IF job.state = 'ready' AND (job.verified_result IS NULL OR job.result_expires_at <= clock_timestamp()) THEN
        UPDATE public.tailor_jobs SET state = 'expired', verified_result = NULL, result_expires_at = NULL
        WHERE id = job.id RETURNING * INTO job;
    END IF;
    IF inserted = 0 AND job.lease_until <= clock_timestamp() THEN
        -- A lease may be recovered only before the irreversible dispatch boundary.
        IF job.state IN ('claimed', 'held') THEN
            UPDATE public.tailor_jobs
            SET state = 'claimed', lease_until = clock_timestamp() + interval '20 minutes',
                lease_token = gen_random_uuid()
            WHERE id = job.id RETURNING * INTO job;
            inserted := 1;
        ELSIF job.state = 'dispatched' THEN
            UPDATE public.tailor_jobs SET state = 'failed' WHERE id = job.id RETURNING * INTO job;
        END IF;
    END IF;
    RETURN jsonb_build_object('job_id', job.id,
        'status', CASE WHEN inserted > 0 THEN 'claimed' WHEN job.state IN ('ready','failed','expired')
                       THEN job.state ELSE 'joined' END,
        'lease_token', CASE WHEN inserted > 0 THEN job.lease_token ELSE NULL END);
END;
$$;

CREATE OR REPLACE FUNCTION public.transition_tailor_job(p_owner uuid, p_job uuid, p_lease uuid, p_action text,
                                              p_verified_result jsonb DEFAULT NULL)
RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = ''
AS $$
DECLARE
    job public.tailor_jobs%ROWTYPE;
    balance integer;
    reserved integer;
BEGIN
    SELECT * INTO job FROM public.tailor_jobs WHERE owner_id = p_owner AND id = p_job FOR UPDATE;
    IF NOT FOUND OR job.lease_token <> p_lease THEN RETURN 'unavailable'; END IF;
    IF job.state = 'ready' AND p_action = 'verified_ready' THEN RETURN 'ready'; END IF;
    IF job.lease_until <= clock_timestamp() THEN RETURN 'expired'; END IF;

    CASE p_action
    WHEN 'hold' THEN
        IF job.state = 'held' THEN RETURN 'held'; END IF;
        IF job.state <> 'claimed' THEN RETURN 'unavailable'; END IF;
        SELECT tokens_balance INTO balance FROM public.token_ledger WHERE user_id = p_owner FOR UPDATE;
        IF NOT FOUND THEN RETURN 'insufficient'; END IF;
        SELECT (count(*) * 3)::integer INTO reserved FROM public.tailor_jobs
        WHERE owner_id = p_owner AND state IN ('held','dispatched') AND lease_until > clock_timestamp();
        IF balance - reserved < 3 THEN RETURN 'insufficient'; END IF;
        job.state := 'held';
    WHEN 'dispatch' THEN
        IF job.state <> 'held' THEN RETURN 'unavailable'; END IF;
        job.state := 'dispatched';
    WHEN 'verified_ready' THEN
        IF job.state <> 'dispatched' THEN RETURN 'unavailable'; END IF;
        IF p_verified_result IS NULL OR p_verified_result->>'mode' IS DISTINCT FROM 'ai_verified'
            OR p_verified_result->'report'->>'pdf_text_check' IS DISTINCT FROM 'passed'
            OR COALESCE(p_verified_result->>'pdf_base64', '') = ''
            OR COALESCE(p_verified_result->>'latex_code', '') = ''
            OR (CASE WHEN jsonb_typeof(p_verified_result->'verified_edits') = 'array'
                    THEN jsonb_array_length(p_verified_result->'verified_edits') = 0 ELSE true END)
        THEN RETURN 'unverified'; END IF;
        PERFORM 1 FROM public.token_ledger WHERE user_id = p_owner FOR UPDATE;
        IF job.lease_until <= clock_timestamp() THEN RETURN 'expired'; END IF;
        UPDATE public.token_ledger SET tokens_balance = tokens_balance - 3,
            transaction_type = 'deduction', action = 'ai_tailor', amount = -3
        WHERE user_id = p_owner AND tokens_balance >= 3;
        IF NOT FOUND THEN RETURN 'insufficient'; END IF;
        INSERT INTO public.tailor_billing_events (job_id, credits) VALUES (job.id, 3);
        job.state := 'ready';
    WHEN 'fail' THEN
        IF job.state = 'ready' THEN RETURN 'unavailable'; END IF;
        job.state := 'failed';
    ELSE RETURN 'unavailable';
    END CASE;

    UPDATE public.tailor_jobs
    SET state = job.state,
        approved_edits = CASE WHEN job.state = 'ready' THEN p_verified_result->'verified_edits' ELSE NULL END,
        approved_edits_expires_at = CASE WHEN job.state = 'ready'
                                 THEN clock_timestamp() + interval '40 minutes' ELSE NULL END,
        verified_result = CASE WHEN job.state = 'ready' THEN p_verified_result ELSE NULL END,
        result_expires_at = CASE WHEN job.state = 'ready' THEN clock_timestamp() + interval '20 minutes' ELSE NULL END
    WHERE id = job.id;
    RETURN job.state;
END;
$$;

CREATE OR REPLACE FUNCTION public.get_tailor_result(p_owner uuid, p_job uuid) RETURNS jsonb
LANGUAGE sql SECURITY DEFINER SET search_path = ''
AS $$
    SELECT verified_result FROM public.tailor_jobs
    WHERE owner_id = p_owner AND id = p_job AND state = 'ready' AND result_expires_at > clock_timestamp()
$$;

CREATE OR REPLACE FUNCTION public.reconcile_tailor_jobs() RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = ''
AS $$
    UPDATE public.tailor_jobs SET state = 'failed'
    WHERE state = 'dispatched' AND lease_until <= clock_timestamp();
    UPDATE public.tailor_jobs SET state = 'expired', verified_result = NULL, result_expires_at = NULL
    WHERE state = 'ready' AND (verified_result IS NULL OR result_expires_at <= clock_timestamp());
    UPDATE public.tailor_jobs SET approved_edits = NULL, approved_edits_expires_at = NULL
    WHERE approved_edits_expires_at <= clock_timestamp();
$$;

CREATE FUNCTION public.get_tailor_approved_edits(p_owner uuid, p_job uuid) RETURNS jsonb
LANGUAGE sql SECURITY DEFINER SET search_path = ''
AS $$
    SELECT approved_edits FROM public.tailor_jobs
    WHERE owner_id = p_owner AND id = p_job AND state IN ('ready', 'expired')
        AND approved_edits_expires_at > clock_timestamp()
$$;

REVOKE ALL ON FUNCTION public.get_tailor_approved_edits(uuid, uuid) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.get_tailor_approved_edits(uuid, uuid) TO service_role;

COMMIT;
