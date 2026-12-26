"""Durable job claims and separate request and export digests."""
import hashlib
import json

from .ingest import PARSER_VERSION
from .requirements import DICTIONARY_VERSION

POLICY_VERSION = "1"


def digest(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def job_keys(owner, request, profile_digest, revision, model, prompt_version, renderer_version):
    rewrite = digest({
        "owner": owner, "source_digest": profile_digest, "revision": revision,
        "jd": request.job_description.replace("\r\n", "\n").strip(),
        "local_only": request.local_only, "language": "en", "parser": PARSER_VERSION,
        "model": model, "prompt": prompt_version, "policy": POLICY_VERSION,
        "dictionary": DICTIONARY_VERSION,
    })
    export = digest({"rewrite": rewrite, "template": request.template_name,
                     "layout": request.layout_mode, "renderer": renderer_version})
    return rewrite, export


def claim(database, owner, content_key, idempotency_key, payload):
    return database.rpc("claim_tailor_job", {
        "p_owner": owner, "p_content_key": content_key,
        "p_idempotency_key": idempotency_key, "p_payload_digest": digest(payload),
    }).execute().data


def transition(database, owner, claim_result, action, verified_result=None):
    return database.rpc("transition_tailor_job", {
        "p_owner": owner, "p_job": claim_result["job_id"],
        "p_lease": claim_result["lease_token"], "p_action": action,
        "p_verified_result": verified_result,
    }).execute().data
