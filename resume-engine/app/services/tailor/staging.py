"""Explicitly gated staging pilot. Missing controls keep tailoring local."""
import base64
import os
from contextlib import contextmanager
from dataclasses import dataclass
from math import floor

from google import genai
from google.genai import types
from redis.exceptions import RedisError

from app.config import TAILOR_ATOMIC_CREDITS_ENABLED, TAILOR_MODEL, TAILOR_REMOTE_ALLOWED
from app.services.llm_client import get_redis_client
from . import telemetry
from .jobs import claim, digest, job_keys, transition
from .local import analyze_tailor, run_local_tailor
from .orchestrator import apply_edits, prepare_rewrite, render_verified_preview, rewrite_preview
from .quota import Limits, ProviderBudget
from .rewrite import PROMPT_VERSION


# Only the exact built-in test pair can pass synthetic-only mode. Do not accept
# caller-provided flags or match on the resume alone (the JD is also transmitted).
SYNTHETIC_PAIR = (
    "Synthetic Candidate\nfixture@example.com\nExperience\n"
    "Engineer | Fixture Labs | Jan 2020 - Dec 2023\n- Developed REST APIs using Spring Boot.",
    "Spring Boot required.",
)


def permits_processing(policy, request):
    if not request.processing_consent or request.local_only:
        return False
    if policy == "synthetic-only":
        return (request.resume_text, request.job_description) == SYNTHETIC_PAIR
    return policy == "approved-client-processing"


@dataclass(frozen=True)
class PilotSettings:
    key: str
    project: str
    model: str
    project_limits: Limits
    user_limits: Limits
    prices: tuple[int, int]
    policy: str


def pilot_settings(environ):
    if (not TAILOR_REMOTE_ALLOWED or not TAILOR_ATOMIC_CREDITS_ENABLED
            or environ.get("TAILOR_DEPLOYMENT") != "staging"
            or environ.get("TAILOR_APPROVED_DATA_POLICY") not in {"synthetic-only", "approved-client-processing"}
            or environ.get("TAILOR_DEDICATED_PROJECT") != "true"):
        return None
    try:
        share = float(environ["TAILOR_BUDGET_FRACTION"])
        if not 0 < share <= 0.8:
            return None
        values = [floor(int(environ[key]) * share) for key in (
            "TAILOR_PROJECT_RPM", "TAILOR_PROJECT_INPUT_TPM", "TAILOR_PROJECT_RPD",
            "TAILOR_DAILY_SPEND_MICROS",
        )]
        prices = (int(environ["TAILOR_INPUT_MICROS_PER_MILLION"]),
                  int(environ["TAILOR_OUTPUT_MICROS_PER_MILLION"]))
        daily_setting = environ["TAILOR_PROJECT_DAILY_TOKENS"].strip()
        daily_tokens = None if daily_setting == "not_applicable" else floor(int(daily_setting) * share)
        if daily_tokens is not None and daily_tokens < 1:
            return None
        user = [int(environ[name]) for name in ("TAILOR_USER_RPM", "TAILOR_USER_INPUT_TPM", "TAILOR_USER_RPD")]
        key = environ["TAILOR_PROJECT_API_KEY"].strip()
        project = environ["TAILOR_PROJECT_ID"].strip()
        if min(*values, *prices, *user) <= 0 or not key or not project:
            return None
        return PilotSettings(key, project, TAILOR_MODEL, Limits(*values, daily_tokens=daily_tokens), Limits(*user), prices,
                             environ["TAILOR_APPROVED_DATA_POLICY"])
    except (KeyError, ValueError, OverflowError):
        return None


@contextmanager
def reservation_lock(redis, job_id):
    lock = redis.lock(f"tailor:render:{job_id}", timeout=60)
    try:
        acquired = lock.acquire(blocking=False)
    except RedisError:
        acquired = False
    try:
        yield acquired
    finally:
        if acquired:
            try:
                lock.release()
            except RedisError:
                pass


def rpc(database, name, **parameters):
    return database.rpc(name, parameters).execute().data


def run_tailoring_request(request, database, owner, idempotency_key=None):
    if request.local_only or not request.processing_consent or (request.export_format != "pdf" and not request.review_only):
        return run_local_tailor(request, database, owner)
    settings = pilot_settings(os.environ)
    if settings is None or not permits_processing(settings.policy, request):
        result = run_local_tailor(request, database, owner)
        result.fallback_reason = "ai_unavailable"
        return result
    analysis = analyze_tailor(request, database, owner)
    _, profile, facts, report, _ = analysis

    def local(reason, details=None):
        result = run_local_tailor(request, database, owner, analysis=analysis)
        if details:
            result.restored = details.get("restored", {})
            result.warnings.extend(details.get("warnings", []))
        result.fallback_reason = reason
        return result

    if profile["warnings"]:
        return local("review_required")
    redis = get_redis_client()
    if redis is None:
        return local("quota_unavailable")
    budget = ProviderBudget(redis, settings.project, settings.project_limits, settings.user_limits)
    content_key, export_key = job_keys(owner, request, digest(profile["resume"]), profile.get("revision"),
                                        settings.model, PROMPT_VERSION, "pdf-v2")
    job = (rpc(database, "find_tailor_job", p_owner=owner, p_content_key=content_key)
           if request.review_only else claim(database, owner, content_key, idempotency_key, request.model_dump(mode="json")))
    if not job:
        return local("approved_edits_unavailable")
    if job["status"] == "conflict":
        return local("idempotency_conflict")
    if job["status"] == "failed":
        return local(job.get("failure_reason") or "interrupted_or_unknown")
    job_id = job["job_id"]
    metadata = {"resume_id": profile.get("resume_id"), "profile_version": profile.get("revision")}
    with reservation_lock(redis, job_id) as acquired:
        if not acquired:
            return local("request_in_progress")
        if job["status"] == "claimed" and request.review_only:
            return local("approved_edits_unavailable")
        if job["status"] != "claimed":
            cached = rpc(database, "get_tailor_result", p_owner=owner, p_job=job_id)
            if not request.review_only and cached and cached.get("export_key") == export_key:
                return {**cached, **metadata, "charged_credits": 0, "cached": True}
            checkpoint = rpc(database, "tailor_render_checkpoint", p_owner=owner, p_job=job_id)
            if not checkpoint:
                return local("expired" if job["status"] == "expired" else "request_unavailable")
            if request.review_only and checkpoint["state"] == "dispatched":
                return local("request_in_progress")
            excluded = set(request.restore_edit_ids)
            if excluded - {edit["id"] for edit in checkpoint["edits"]}:
                return local("unknown_review_edit")
            edits = [edit for edit in checkpoint["edits"] if edit["id"] not in excluded]
            approved = apply_edits(profile["resume"], facts, edits, report)
            if request.export_format == "docx":
                from .docx_export import render_docx
                try:
                    output = render_docx(approved)
                except (OSError, ValueError):
                    return local("export_failed")
                return {"mode": "ai_verified", "docx_base64": base64.b64encode(output).decode("ascii"),
                        "charged_credits": 0, "cached": True}
            result = render_verified_preview(approved, report, request.template_name, edits, {}, request.layout_mode)
            if result["status"] != "verified":
                return local(result["status"], result)
            if checkpoint["state"] == "dispatched":
                recovered = {**job, "lease_token": checkpoint["lease_token"]}
                if transition(database, owner, recovered, "verified_ready",
                              {**result, "export_key": export_key}) != "ready":
                    return local("charge_unavailable")
                telemetry.count("credit_delta", -3)
                return {**result, **metadata, "charged_credits": 3, "cached": True}
            return {**result, "charged_credits": 0, "cached": True}

        prepared = prepare_rewrite(profile["resume"], facts, report, request.template_name,
                                   request.layout_mode, profile.get("page_count") or request.original_pages,
                                   max_input=min(settings.project_limits.input_tpm, settings.user_limits.input_tpm, 6000))
        if prepared is None:
            transition(database, owner, job, "fail", {"reason": "no_edits"})
            return local("no_eligible_edits")
        hold = transition(database, owner, job, "hold")
        if hold != "held":
            transition(database, owner, job, "fail")
            return local("insufficient" if hold == "insufficient" else "credit_hold_unavailable")
        options = types.HttpOptions(client_args={"event_hooks": {"request": [telemetry.on_request]}})
        with genai.Client(api_key=settings.key, http_options=options) as client:
            result = rewrite_preview(
                resume=profile["resume"], facts=facts, report=report, template=request.template_name,
                client=client, model=settings.model, budget=budget, owner=owner, prepared=prepared,
                prices=settings.prices, layout_mode=request.layout_mode,
                before_dispatch=lambda: transition(database, owner, job, "dispatch") == "dispatched",
                persist_edits=lambda edits: rpc(database, "checkpoint_tailor_edits", p_owner=owner,
                                               p_job=job_id, p_lease=job["lease_token"], p_edits=edits),
            )
        if result["status"] != "verified":
            if result["status"] not in {"export_failed", "layout_review"}:
                reason = ("validation" if result["status"] in {"invalid_patch", "no_verified_edits"}
                          else "quota" if result["status"] in {"rpm", "tpm", "rpd", "spend", "daily_tokens",
                                                              "cooldown", "quota_unavailable"} else "provider")
                transition(database, owner, job, "fail", {"reason": reason})
            return local(result["status"], result)
        if transition(database, owner, job, "verified_ready", {**result, "export_key": export_key}) != "ready":
            return local("charge_unavailable")
        telemetry.count("credit_delta", -3)
        return {**result, **metadata, "charged_credits": 3, "cached": False}
