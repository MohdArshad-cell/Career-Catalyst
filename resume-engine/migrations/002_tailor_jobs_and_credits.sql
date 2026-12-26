BEGIN;

CREATE TABLE public.tailor_jobs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL,
    content_key text NOT NULL CHECK (content_key ~ '^[0-9a-f]{64}$'),
    lease_token uuid NOT NULL DEFAULT gen_random_uuid(),
    lease_until timestamptz NOT NULL,
    state text NOT NULL DEFAULT 'claimed'
        CHECK (state IN ('claimed', 'held', 'dispatched', 'ready', 'failed')),
    verified_result jsonb,
    result_expires_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (owner_id, content_key),
    UNIQUE (owner_id, id)
);

CREATE TABLE public.tailor_idempotency (
    owner_id uuid NOT NULL,
    request_key text NOT NULL,
    payload_digest text NOT NULL,
    job_id uuid NOT NULL,
    PRIMARY KEY (owner_id, request_key),
    FOREIGN KEY (owner_id, job_id) REFERENCES public.tailor_jobs (owner_id, id) ON DELETE CASCADE
);

CREATE TABLE public.tailor_billing_events (
    job_id uuid PRIMARY KEY REFERENCES public.tailor_jobs(id) ON DELETE CASCADE,
    credits integer NOT NULL CHECK (credits = 3),
    charged_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX tailor_jobs_owner_holds ON public.tailor_jobs (owner_id, lease_until)
WHERE state IN ('held', 'dispatched');

ALTER TABLE public.tailor_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.tailor_idempotency ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.tailor_billing_events ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.tailor_jobs, public.tailor_idempotency, public.tailor_billing_events
FROM PUBLIC, anon, authenticated;

-- A single ledger row lock serializes debits and top-ups with tailor holds.
CREATE FUNCTION public.apply_credit_delta(p_owner uuid, p_delta integer, p_action text)
RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = ''
AS $$
DECLARE
    balance integer;
    reserved integer;
BEGIN
    SELECT tokens_balance INTO balance FROM public.token_ledger
    WHERE user_id = p_owner FOR UPDATE;
    IF NOT FOUND THEN RETURN NULL; END IF;
    SELECT (count(*) * 3)::integer INTO reserved FROM public.tailor_jobs
    WHERE owner_id = p_owner AND state IN ('held', 'dispatched') AND lease_until > clock_timestamp();
    IF p_delta < 0 AND balance - reserved + p_delta < 0 THEN RETURN NULL; END IF;

    UPDATE public.token_ledger
    SET tokens_balance = balance + p_delta,
        transaction_type = CASE WHEN p_delta < 0 THEN 'deduction' ELSE 'purchase' END,
        action = p_action, amount = p_delta
    WHERE user_id = p_owner;
    RETURN balance + p_delta;
END;
$$;

CREATE FUNCTION public.claim_tailor_job(p_owner uuid, p_content_key text,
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
        IF FOUND AND request.payload_digest <> p_payload_digest THEN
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
        'status', CASE WHEN inserted > 0 THEN 'claimed' WHEN job.state IN ('ready','failed')
                       THEN job.state ELSE 'joined' END,
        'lease_token', CASE WHEN inserted > 0 THEN job.lease_token ELSE NULL END);
END;
$$;

CREATE FUNCTION public.transition_tailor_job(p_owner uuid, p_job uuid, p_lease uuid, p_action text,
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
        verified_result = CASE WHEN job.state = 'ready' THEN p_verified_result ELSE NULL END,
        result_expires_at = CASE WHEN job.state = 'ready' THEN clock_timestamp() + interval '20 minutes' ELSE NULL END
    WHERE id = job.id;
    RETURN job.state;
END;
$$;

CREATE FUNCTION public.get_tailor_result(p_owner uuid, p_job uuid) RETURNS jsonb
LANGUAGE sql SECURITY DEFINER SET search_path = ''
AS $$
    SELECT verified_result FROM public.tailor_jobs
    WHERE owner_id = p_owner AND id = p_job AND state = 'ready' AND result_expires_at > clock_timestamp()
$$;

CREATE FUNCTION public.reconcile_tailor_jobs() RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = ''
AS $$
    UPDATE public.tailor_jobs SET state = 'failed'
    WHERE state = 'dispatched' AND lease_until <= clock_timestamp();
    UPDATE public.tailor_jobs SET verified_result = NULL, result_expires_at = NULL
    WHERE result_expires_at <= clock_timestamp();
$$;

REVOKE ALL ON FUNCTION public.apply_credit_delta(uuid, integer, text),
    public.claim_tailor_job(uuid, text, text, text),
    public.transition_tailor_job(uuid, uuid, uuid, text, jsonb),
    public.get_tailor_result(uuid, uuid), public.reconcile_tailor_jobs()
FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.apply_credit_delta(uuid, integer, text),
    public.claim_tailor_job(uuid, text, text, text),
    public.transition_tailor_job(uuid, uuid, uuid, text, jsonb),
    public.get_tailor_result(uuid, uuid), public.reconcile_tailor_jobs()
TO service_role;

COMMIT;
