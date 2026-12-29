BEGIN;
-- Private to the backend. Only opaque, authenticated ciphertext reaches this table.
CREATE TABLE public.review_results (
    owner_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    operation text NOT NULL CHECK (operation IN ('ai_evaluate','ai_coverletter')),
    content_key text NOT NULL CHECK (content_key ~ '^[0-9a-f]{64}$'),
    payload text NOT NULL,
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (owner_id, operation, content_key)
);
CREATE INDEX review_results_expiry ON public.review_results(expires_at);
ALTER TABLE public.review_results ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.review_results FROM public, anon, authenticated, service_role;
GRANT SELECT, INSERT, DELETE ON public.review_results TO service_role;
CREATE POLICY backend_reports ON public.review_results FOR ALL TO service_role
    USING (true) WITH CHECK (true);

-- Lookup before checking balance so an owner with zero remaining credits can
-- reopen the same verified result. Only a new publication can debit the ledger.
CREATE FUNCTION public.review_result(p_owner uuid, p_operation text, p_key text,
                                     p_payload text DEFAULT NULL)
RETURNS jsonb LANGUAGE plpgsql SECURITY INVOKER SET search_path = ''
AS $$
DECLARE
    previous text;
    price integer;
BEGIN
    price := CASE p_operation WHEN 'ai_evaluate' THEN 2 WHEN 'ai_coverletter' THEN 1 END;
    IF price IS NULL OR p_owner IS NULL OR p_key IS NULL OR p_key !~ '^[0-9a-f]{64}$' THEN
        RAISE EXCEPTION 'Invalid report identity';
    END IF;
    PERFORM pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(p_owner::text, 0));
    DELETE FROM public.review_results WHERE expires_at <= clock_timestamp();
    SELECT payload INTO previous FROM public.review_results
        WHERE owner_id=p_owner AND operation=p_operation AND content_key=p_key;
    IF FOUND THEN
        RETURN jsonb_build_object('status','cached','payload',previous,'charged',0);
    END IF;
    IF p_payload IS NULL THEN
        IF NOT EXISTS (
            SELECT 1 FROM public.token_ledger WHERE user_id=p_owner
            AND tokens_balance >= price + (
                SELECT count(*) * 3 FROM public.tailor_jobs
                WHERE owner_id=p_owner AND state IN ('held', 'dispatched') AND lease_until > clock_timestamp()
            )
        ) THEN
            RETURN jsonb_build_object('status','insufficient');
        END IF;
        RETURN jsonb_build_object('status','new');
    END IF;
    IF length(p_payload) NOT BETWEEN 100 AND 2000000 THEN
        RAISE EXCEPTION 'Invalid report size';
    END IF;
    IF public.apply_credit_delta(p_owner,-price,p_operation) IS NULL THEN
        RETURN jsonb_build_object('status','insufficient');
    END IF;
    INSERT INTO public.review_results VALUES
        (p_owner,p_operation,p_key,p_payload,clock_timestamp() + interval '1 hour');
    RETURN jsonb_build_object('status','saved','charged',price);
END;
$$;
REVOKE ALL ON FUNCTION public.review_result(uuid,text,text,text) FROM public, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.review_result(uuid,text,text,text) TO service_role;
COMMIT;
