BEGIN;
-- Serialize explicit resubmissions with the existing claim. Preserve the original
-- job, request keys and billing event so delayed deliveries can never debit twice.
CREATE FUNCTION public.claim_resume_generation(p_owner uuid, p_content_key text,
                                               p_idempotency_key text, p_payload_digest text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = ''
AS $$
DECLARE
    job public.tailor_jobs%ROWTYPE;
BEGIN
    PERFORM pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(p_owner::text, 0));
    SELECT * INTO job FROM public.tailor_jobs
    WHERE owner_id=p_owner AND content_key=p_content_key FOR UPDATE;
    IF FOUND AND nullif(btrim(p_idempotency_key),'') IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM public.tailor_idempotency WHERE owner_id=p_owner AND request_key=p_idempotency_key
    ) AND (
        (job.state='failed' AND job.failure_reason IN ('provider','validation')) OR
        (job.state IN ('expired','ready') AND
         coalesce(job.approved_edits_expires_at, job.result_expires_at, job.lease_until) <= clock_timestamp())
    ) THEN
        UPDATE public.tailor_jobs SET content_key=encode(sha256(convert_to(job.id::text,'UTF8')),'hex'),
            verified_result=NULL, approved_edits=NULL,
            state=CASE WHEN job.state='ready' THEN 'expired' ELSE job.state END
        WHERE id=job.id;
    END IF;
    RETURN public.claim_tailor_job(p_owner,p_content_key,p_idempotency_key,p_payload_digest);
END;
$$;
REVOKE ALL ON FUNCTION public.claim_resume_generation(uuid,text,text,text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.claim_resume_generation(uuid,text,text,text) TO service_role;
COMMIT;
