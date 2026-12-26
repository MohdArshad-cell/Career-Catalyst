BEGIN;

CREATE FUNCTION public.checkpoint_tailor_edits(p_owner uuid, p_job uuid, p_lease uuid, p_edits jsonb)
RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = ''
AS $$
BEGIN
    IF jsonb_typeof(p_edits) IS DISTINCT FROM 'array' THEN RETURN false; END IF;
    IF jsonb_array_length(p_edits) NOT BETWEEN 1 AND 33 THEN RETURN false; END IF;
    UPDATE public.tailor_jobs
    SET approved_edits = p_edits, approved_edits_expires_at = lease_until
    WHERE owner_id = p_owner AND id = p_job AND lease_token = p_lease
        AND state = 'dispatched' AND approved_edits IS NULL AND lease_until > clock_timestamp();
    RETURN FOUND;
END;
$$;

CREATE FUNCTION public.tailor_render_checkpoint(p_owner uuid, p_job uuid) RETURNS jsonb
LANGUAGE sql SECURITY DEFINER SET search_path = ''
AS $$
    SELECT jsonb_build_object('edits', approved_edits, 'lease_token', lease_token, 'state', state)
    FROM public.tailor_jobs
    WHERE owner_id = p_owner AND id = p_job AND state IN ('ready', 'expired', 'dispatched')
        AND approved_edits_expires_at > clock_timestamp()
$$;

CREATE FUNCTION public.find_tailor_job(p_owner uuid, p_content_key text) RETURNS jsonb
LANGUAGE sql SECURITY DEFINER SET search_path = ''
AS $$
    SELECT jsonb_build_object('job_id', id, 'status', state)
    FROM public.tailor_jobs WHERE owner_id = p_owner AND content_key = p_content_key
$$;

CREATE FUNCTION public.tailor_request_status(p_owner uuid, p_request_key text) RETURNS text
LANGUAGE sql SECURITY DEFINER SET search_path = ''
AS $$
    SELECT CASE WHEN jobs.state = 'dispatched' AND jobs.approved_edits IS NOT NULL
                THEN 'rendering' ELSE jobs.state END
    FROM public.tailor_idempotency requests
    JOIN public.tailor_jobs jobs ON jobs.id = requests.job_id AND jobs.owner_id = requests.owner_id
    WHERE requests.owner_id = p_owner AND requests.request_key = p_request_key
$$;

REVOKE ALL ON FUNCTION public.checkpoint_tailor_edits(uuid, uuid, uuid, jsonb),
    public.tailor_render_checkpoint(uuid, uuid), public.find_tailor_job(uuid, text), public.tailor_request_status(uuid, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.checkpoint_tailor_edits(uuid, uuid, uuid, jsonb),
    public.tailor_render_checkpoint(uuid, uuid), public.find_tailor_job(uuid, text), public.tailor_request_status(uuid, text) TO service_role;

COMMIT;
