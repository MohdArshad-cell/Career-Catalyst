"""Owner-scoped lazy backfill for legacy Vault entries."""
from hashlib import sha256

from .ingest import PARSER_VERSION, import_text


class ProfileNotFound(Exception):
    pass


class ProfileConflict(Exception):
    pass


def get_profile(database, owner, resume_id, expected=None):
    result = (database.table("user_resumes").select("id,resume_name,resume_text,tailor_source_version")
              .eq("id", resume_id).eq("user_id", owner).limit(1).execute())
    if not result.data:
        raise ProfileNotFound
    saved = result.data[0]
    source = saved["resume_text"]
    digest = sha256(source.encode("utf-8")).hexdigest()
    result = (database.table("resume_profiles").select("source_version,revision,content_digest,parser_version,profile,warnings")
              .eq("source_resume_id", resume_id).eq("owner_id", owner)
              .order("revision", desc=True).limit(1).execute())
    profile = result.data[0] if result.data else None
    current = (profile and profile["content_digest"] == digest
               and profile["parser_version"] == PARSER_VERSION
               and profile["source_version"] == saved["tailor_source_version"])
    if expected is not None and (not current or expected != profile["revision"]):
        raise ProfileConflict
    if not current:
        imported = import_text(source)
        warnings = imported.pop("warnings")
        imported["facts"] = [fact.model_dump() for fact in imported["facts"]]
        result = database.rpc("write_resume_profile", {
            "p_owner": owner, "p_resume": resume_id, "p_source": source,
            "p_digest": digest, "p_parser": PARSER_VERSION,
            "p_profile": imported, "p_warnings": warnings,
            "p_source_version": saved["tailor_source_version"],
        }).execute()
        if not result.data:
            raise ProfileConflict
        profile = result.data[0]
    return {**profile["profile"], "warnings": profile["warnings"],
            "resume_id": saved["id"], "resume_name": saved["resume_name"],
            "revision": profile["revision"]}
