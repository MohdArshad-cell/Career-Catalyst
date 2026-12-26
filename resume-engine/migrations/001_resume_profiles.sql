BEGIN;

ALTER TABLE public.user_resumes ADD COLUMN tailor_source_version bigint NOT NULL DEFAULT 1;

CREATE FUNCTION public.update_tailor_source_version() RETURNS trigger
LANGUAGE plpgsql SET search_path = ''
AS $$
BEGIN
    NEW.tailor_source_version := OLD.tailor_source_version;
    IF NEW.resume_text IS DISTINCT FROM OLD.resume_text THEN
        NEW.tailor_source_version := OLD.tailor_source_version + 1;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER user_resumes_tailor_revision BEFORE UPDATE ON public.user_resumes
FOR EACH ROW EXECUTE FUNCTION public.update_tailor_source_version();

CREATE TABLE public.resume_profiles (
    owner_id uuid NOT NULL,
    source_resume_id uuid NOT NULL REFERENCES public.user_resumes(id) ON DELETE CASCADE,
    source_version bigint NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    content_digest text NOT NULL CHECK (content_digest ~ '^[0-9a-f]{64}$'),
    parser_version text NOT NULL,
    profile jsonb NOT NULL,
    warnings jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (source_resume_id, revision)
);

ALTER TABLE public.resume_profiles ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.resume_profiles FROM PUBLIC, anon, authenticated;
GRANT SELECT ON public.resume_profiles TO service_role;

-- Serialize concurrent backfill and corrections against the saved resume.
-- Only the application service role can call this function.
CREATE FUNCTION public.write_resume_profile(
    p_owner uuid, p_resume uuid, p_source text, p_digest text,
    p_parser text, p_profile jsonb, p_warnings jsonb, p_source_version bigint
) RETURNS SETOF public.resume_profiles
LANGUAGE plpgsql SECURITY DEFINER SET search_path = ''
AS $$
DECLARE
    current_source text;
    current_version bigint;
    latest public.resume_profiles%ROWTYPE;
BEGIN
    SELECT resume_text, tailor_source_version INTO current_source, current_version FROM public.user_resumes
    WHERE id = p_resume AND user_id = p_owner FOR UPDATE;
    IF NOT FOUND OR current_source IS DISTINCT FROM p_source OR current_version <> p_source_version THEN
        RETURN;
    END IF;

    SELECT * INTO latest FROM public.resume_profiles
    WHERE source_resume_id = p_resume AND owner_id = p_owner
    ORDER BY revision DESC LIMIT 1;

    IF latest.source_version = current_version AND latest.content_digest = p_digest AND latest.parser_version = p_parser THEN
        RETURN NEXT latest;
        RETURN;
    END IF;

    RETURN QUERY INSERT INTO public.resume_profiles
        (owner_id, source_resume_id, source_version, revision, content_digest, parser_version, profile, warnings)
    VALUES (p_owner, p_resume, current_version, COALESCE(latest.revision, 0) + 1,
            p_digest, p_parser, p_profile, p_warnings)
    RETURNING *;
END;
$$;

REVOKE ALL ON FUNCTION public.write_resume_profile(uuid, uuid, text, text, text, jsonb, jsonb, bigint)
    FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.write_resume_profile(uuid, uuid, text, text, text, jsonb, jsonb, bigint)
    TO service_role;

COMMIT;
