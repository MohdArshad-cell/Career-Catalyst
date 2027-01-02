"""Durable job claims and separate request and export digests."""
import hashlib
import json
from datetime import datetime, timedelta, timezone

from .ingest import PARSER_VERSION

POLICY_VERSION = "2"
LEGACY_PROMPTS = ("recruiter-16", "recruiter-15", "recruiter-14", "recruiter-13")


def digest(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def job_keys(owner, request, profile_digest, revision, model, prompt_version, renderer_version):
    # Old keys remain usable for existing download tabs. New keys also distinguish
    # separate Vault entries with identical content and revision numbers.
    if request.resume_id and prompt_version not in LEGACY_PROMPTS:
        profile_digest = digest([str(request.resume_id), profile_digest])
    rewrite = digest({
        "owner": owner, "source_digest": profile_digest, "revision": revision,
        "jd": request.job_description.replace("\r\n", "\n").strip(),
        "local_only": request.local_only, "language": "en", "parser": PARSER_VERSION,
        "model": model, "prompt": prompt_version, "policy": POLICY_VERSION,
    })
    export = digest({"rewrite": rewrite, "template": request.template_name,
                     "layout": request.layout_mode, "pages": request.original_pages, "renderer": renderer_version})
    return rewrite, export


def claim(database, owner, content_key, idempotency_key, payload):
    return database.rpc("claim_resume_generation", {
        "p_owner": owner, "p_content_key": content_key,
        "p_idempotency_key": idempotency_key, "p_payload_digest": digest(payload),
    }).execute().data


def transition(database, owner, claim_result, action, verified_result=None):
    return database.rpc("transition_tailor_job", {
        "p_owner": owner, "p_job": claim_result["job_id"],
        "p_lease": claim_result["lease_token"], "p_action": action,
        "p_verified_result": verified_result,
    }).execute().data


def release_export_hold(database, owner, job, approved):
    """Atomically release the hold and retain the generated document for ten minutes.

    'expired' is the existing edits-only state. No billable PDF, ledger transaction
    or new RPC is needed. Subsequent reads use tailor_render_checkpoint's DB clock.
    """
    now = datetime.now(timezone.utc)
    query = (database.table("tailor_jobs")
              .update({"state": "expired", "approved_edits": [approved],
                       "approved_edits_expires_at": (now + timedelta(minutes=10)).isoformat()})
              .eq("owner_id", owner).eq("id", job["job_id"]).eq("lease_token", job["lease_token"])
              .eq("state", "dispatched")
              .gt("lease_until", now.isoformat()))
    return bool(query.execute().data)
