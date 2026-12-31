"""Owner-scoped single generation, checkpoint, offline render and atomic debit."""
import base64
from collections import OrderedDict
from threading import Lock
from time import monotonic, time
from uuid import uuid4

from fastapi import HTTPException
from redis.exceptions import RedisError

from app.config import TAILOR_REMOTE_ALLOWED, TAILOR_ATOMIC_CREDITS_ENABLED
from app.generator import ResumeGenerator, PreviewError
from app.services.shared import get_redis_client
from . import telemetry
from .telemetry import timed
from .docx_export import render_docx
from .emphasis import Emphasis
from .export_checks import check_pdf
from .generation import (apply_proposal, generate, local_match, prepare, NoImprovement, PROMPT_VERSION)
from app.services.ai_gateway import CACHE_FAMILY, DailyRequestLimit, ProviderUnavailable, ProviderRejected
from .ingest import flatten, import_text
from .jobs import claim, digest, job_keys, save_partial, transition
from .layout import PAGE_LIMIT
from .profile import get_profile


# Keep verified downloads in this worker only. Every lookup still requires an
# owner-checked job claim or a live render checkpoint. Never cache pending edits.
_downloads = OrderedDict()
_downloads_lock = Lock()


def cached_download(key, result=None):
    now = monotonic()
    with _downloads_lock:
        while _downloads and next(iter(_downloads.values()))[0] <= now:
            _downloads.popitem(last=False)
        if result is None:
            entry = _downloads.get(key)
            if entry:
                telemetry.count("export_cache_hits")
                telemetry.label("cache", "worker")
                return {**entry[1], "charged_credits": 0, "cached": True}
        elif sum(len(result.get(k, "")) for k in ("pdf_base64", "docx_base64", "latex_code")) <= 512_000:
            _downloads[key] = (now + 600, result)
            _downloads.move_to_end(key)
            if len(_downloads) > 16:
                _downloads.popitem(last=False)


def has_download(owner, job_id):
    with _downloads_lock:
        return any(key[:2] == (owner, job_id) and expires > monotonic()
                   for key, (expires, _) in _downloads.items())


def render(document, request):
    content = document["resume"]
    emphasis = Emphasis(request.job_description, content.get("skills"), document.get("focus_terms", []))
    notes = list(document["warnings"])
    missing = content.get("missing_link_labels")
    if missing:
        notes.append("Missing URLs for " + ", ".join(missing) +
                     ". Upload the original PDF or paste the full links in your contact details.")
    if request.export_format == "docx":
        return {"docx_base64": base64.b64encode(timed("docx", render_docx, content, emphasis=emphasis)).decode(), "warnings": notes}
    generator = ResumeGenerator()
    limit = PAGE_LIMIT.get(request.layout_mode)
    if request.layout_mode == "preserve":
        limit = request.original_pages
    # Relax the dense Classic list spacing only for short structured resumes.
    # Keep this hint out of the saved document and every other consumer.
    if request.template_name == "classic" and not content.get("source_sections"):
        rows = [v for v in flatten(content) if isinstance(v, str) and v]
        if len(rows) <= 52 and sum(len(v) for v in rows) <= 1850:
            content = dict(content, tailor_roomy=True)
    try:
        source, pdf = timed("preview", generator.render_preview, request.template_name, content, emphasis=emphasis)
        pages, _, issues = timed("verify_pdf", check_pdf, pdf, content)
        if limit and pages > limit and (pages == limit + 1 or issues):
            try:
                compact, smaller = generator.compile_preview(generator.compact_source(source), single_pass=True)
                count, _, problems = timed("verify_pdf", check_pdf, smaller, content)
                if count < pages and not problems:
                    source, pdf, pages, issues = compact, smaller, count, problems
            except PreviewError:
                # An optional layout pass should never invalidate a verified first pass.
                pass
        if issues:
            # check_pdf returns fixed field names and positions, never resume text.
            telemetry.logger.warning("tailor_pdf_verification template=%s issues=%s",
                                     request.template_name, issues[:4])
            raise HTTPException(422, "PDF verification failed. Try another template. " + issues[0])
        if limit and pages > limit:
            notes.append(f"Kept all your content on {pages} pages to maintain readable text.")
    except PreviewError as error:
        telemetry.logger.warning("tailor_compile template=%s code=%s", request.template_name, error.code)
        raise HTTPException(503, "PDF compilation failed. Try another template.") from None
    return {"latex_code": source, "pdf_base64": base64.b64encode(pdf).decode(),
            "warnings": notes, "report": {"pdf_text_check": "passed"}}


def rpc(database, name, **params):
    return timed("db", database.rpc(name, params).execute).data


def new_document(database, owner, job, prepared, redis):
    try:
        resume, sources, data = prepared
        if timed("db", transition, database, owner, job, "hold") != "held":
            raise HTTPException(402, "You need 3 available credits to tailor a resume.")

        def dispatch():
            return timed("db", transition, database, owner, job, "dispatch") == "dispatched"

        proposal = timed("gateway", generate, data, redis, owner, dispatch)
        telemetry.label("ai_outcome", "proposal_received")
        try:
            approved = timed("validate", apply_proposal, resume, sources, data, proposal)
        except NoImprovement as error:
            if not error.document:
                raise
            # Only independently validated, below-price improvements reach this branch.
            telemetry.count("partial_recovery")
            approved = dict(error.document, mode="verified_partial")
            approved["warnings"] = ["Partial AI tailoring. Verified improvements kept at no charge."]
            if not timed("db", save_partial, database, owner, job, approved):
                raise HTTPException(503, "Could not save your partial result. No credits were charged.")
            return approved
    except Exception as error:
        reason = "quota" if getattr(error, "status_code", None) == 429 else "provider"
        if isinstance(error, NoImprovement) or getattr(error, "status_code", None) == 422:
            reason = "validation"
        timed("db", transition, database, owner, job, "fail", {"reason": reason})
        raise
    if not rpc(database, "checkpoint_tailor_edits", p_owner=owner, p_job=job["job_id"],
               p_lease=job["lease_token"], p_edits=[approved]):
        timed("db", transition, database, owner, job, "fail", {"reason": "provider"})
        raise HTTPException(503, "Could not save the verified changes. Please check your connection.")
    return approved


def free_export(profile, request, owner, job_id, export_key, fallback, retry_at, prepared=None):
    """An unbilled preview is never an AI success, including on a cache hit."""
    telemetry.label("ai_outcome", "local")
    telemetry.label("fallback", fallback)
    key = (owner, job_id, export_key, request.export_format, fallback)
    hit = cached_download(key)
    if hit:
        return hit
    document = timed("local_match", local_match, profile, request.job_description, prepared=prepared)
    messages = {
        "daily": "Daily AI request limit reached.",
        "rate_limit": "Gemini is temporarily rate limited.",
        "application_limit": "The application rate limit was reached.",
        "configuration": "AI model access is unavailable.",
        "schema": "Gemini rejected the response format.",
        "outage": "Gemini was unavailable.",
        "rejected": "Gemini rejected this request.",
        "invalid_response": "Gemini returned an unreadable or incomplete response.",
        "already_optimized": "Gemini proposed no changes.",
        "retained": "No AI changes passed verification.",
    }
    note = messages.get(fallback, "No verified AI improvement was available.")
    if document["mode"] == "original":
        note += " Original wording retained."
    else:
        note += " Locally optimized."
    if fallback == "daily":
        telemetry.count("daily_limit_fallback")
    elif fallback in {"outage", "rejected"}:
        telemetry.count("provider_fallback")
    result = {**render(document, request), "mode": document["mode"], "job_id": job_id,
              "resume_id": profile.get("resume_id"), "profile_version": profile.get("revision"),
              "fallback": fallback, "retry_at": retry_at,
              "charged_credits": 0, "cached": False}
    result["warnings"].insert(0, note + " No credits were charged.")
    cached_download(key, result)
    return result


def remember_fallback(redis, key, job_id, error):
    delay = int((error.headers or {}).get("Retry-After", "60"))
    info = getattr(error, "result", None)
    if isinstance(error, NoImprovement):
        reason = error.reason
    elif isinstance(error, DailyRequestLimit):
        reason = "daily"
    elif error.status_code == 429:
        reason = ("application_limit" if getattr(info, "quota_scope", "") in
                  {"service", "user", "application"} else "rate_limit")
    elif getattr(info, "error_category", "") in {"configuration", "key_invalid", "no_eligible_model",
                                                "access", "permission", "project_restricted"}:
        reason = "configuration"
    elif getattr(info, "error_category", "") == "response_schema":
        reason = "schema"
    elif isinstance(error, ProviderRejected):
        reason = "rejected"
    else:
        reason = "outage"
    retry_at = int(time()) + max(1, delay)
    marker = f"{reason}:{retry_at}:{job_id}"
    # Retain the render handle separately. Retrying AI does not change the
    # previous PDF or trigger AI when that preview is exported from another tab.
    try:
        timed("redis", redis.set, f"{key}:{job_id}", marker, ex=max(1200, delay + 120))
        if reason != "daily":
            timed("redis", redis.set, key, marker, ex=max(delay, 180 if isinstance(error, NoImprovement) else 1))
    except RedisError:
        telemetry.count("original_cache_failed")
    return reason, retry_at


def _run(request, database, owner, idempotency_key=None):
    if request.local_only:
        # Older clients explicitly prohibit remote processing.
        profile = (timed("profile", get_profile, database, owner, str(request.resume_id), request.profile_version)
                   if request.resume_id else timed("import", import_text, request.resume_text))
        if profile["warnings"]:
            raise HTTPException(422, "Check the source text before local export.")
        return {**render(profile, request), "mode": "local", "charged_credits": 0}
    if not request.processing_consent:
        raise HTTPException(422, "Confirm that Gemini may process your resume and job description.")

    replay = request.job_id or request.review_only or request.export_format == "docx"
    if not replay and not (TAILOR_REMOTE_ALLOWED and TAILOR_ATOMIC_CREDITS_ENABLED):
        raise HTTPException(503, "AI tailoring is disabled. Please contact the site administrator.")
    profile = (timed("profile", get_profile, database, owner, str(request.resume_id), request.profile_version)
               if request.resume_id else timed("import", import_text, request.resume_text))
    content_key, export_key = job_keys(owner, request, digest(profile["source"]),
                                        profile.get("revision"), CACHE_FAMILY, PROMPT_VERSION, "6")
    redis = timed("redis", get_redis_client)
    if redis is None:
        raise HTTPException(503, "Tailoring is temporarily unavailable. Please try again later.")
    original_key = f"tailor:local:{content_key}"
    reference = request.job_id or request.regenerate_from
    try:
        marker = timed("redis", redis.get, f"{original_key}:{reference}" if reference else original_key)
        if isinstance(marker, bytes):
            marker = marker.decode("ascii")
        if marker:
            reason, reset, preview_id = marker.split(":")
            if not request.regenerate_from:
                telemetry.label("cache", "local_preview")
                return free_export(profile, request, owner, preview_id, export_key, reason, int(reset))
            if int(reset) > time():
                raise HTTPException(429, "Please wait for the AI retry window.",
                                    headers={"Retry-After": str(max(1, int(reset)-int(time())))})
            # A stale retry link cannot bypass a newer preview's cooldown.
            current = timed("redis", redis.get, original_key)
            if current and current not in (marker, marker.encode()):
                raise HTTPException(409, "A more recent result is available. Reopen the original inputs.")
        elif request.regenerate_from:
            raise HTTPException(409, "This retry window has expired. Start a new request.")
    except RedisError:
        raise HTTPException(503, "Could not check the previous result. Please try again later.") from None
    if replay:
        job = rpc(database, "find_tailor_job", p_owner=owner, p_content_key=content_key)
        if not job or (request.job_id and str(request.job_id) != job["job_id"]):
            raise HTTPException(409, "This preview is unavailable. Check the original resume and job.")
    else:
        payload = request.model_dump(mode="json")
        job = timed("db", claim, database, owner, content_key, idempotency_key or str(uuid4()), payload)
    if not job or job["status"] in {"failed", "conflict"}:
        raise HTTPException(409, "This request could not be completed. Start a new request.")
    job_id = job["job_id"]
    cache_key = (owner, job_id, export_key, request.export_format)
    if job["status"] == "ready":
        hit = cached_download(cache_key)
        if hit:
            # A fresh claim enforces result expiry. A replay lookup only
            # identifies the job, so also check the approved content lease.
            if replay:
                checkpoint = rpc(database, "tailor_render_checkpoint", p_owner=owner, p_job=job_id)
                if not checkpoint or not checkpoint["edits"] or checkpoint["state"] not in {"ready", "expired"}:
                    raise HTTPException(409, "The preview expired or is still processing. Check your request.")
            return hit
    lock = redis.lock(f"tailor:render:{job_id}", timeout=110)
    if not timed("redis", lock.acquire, blocking=False):
        raise HTTPException(409, "Your resume is already being prepared. Please wait.")
    try:
        fresh = job["status"] == "claimed" and not replay
        charge = fresh
        if fresh:
            try:
                prepared = timed("prepare", prepare, profile, request.job_description)
            except Exception:
                timed("db", transition, database, owner, job, "fail", {"reason": "no_edits"})
                raise
            try:
                approved = new_document(database, owner, job, prepared, redis)
            except HTTPException as error:
                if not isinstance(error, (NoImprovement, ProviderUnavailable, ProviderRejected)) and error.status_code != 429:
                    raise
                preview_id = str(uuid4()) if error.status_code == 429 else job_id
                reason, reset = remember_fallback(redis, original_key, preview_id, error)
                return free_export(profile, request, owner, preview_id, export_key, reason, reset, prepared)
            if request.regenerate_from:
                try:
                    timed("redis", redis.delete, original_key)
                except RedisError:
                    telemetry.count("original_cache_failed")
        else:
            # Recover the original verified PDF after a cold start. A normal
            # template switch only needs the smaller approved-edits checkpoint.
            if (request.export_format == "pdf" and job["status"] == "ready"
                    and (not replay or not has_download(owner, job_id))):
                cached = rpc(database, "get_tailor_result", p_owner=owner, p_job=job_id)
                if cached and cached.get("export_key") == export_key:
                    telemetry.label("cache", "database")
                    result = {**cached, "verified_edits": [], "charged_credits": 0, "cached": True,
                              "job_id": job_id}
                    cached_download(cache_key, result)
                    return result
            checkpoint = rpc(database, "tailor_render_checkpoint", p_owner=owner, p_job=job_id)
            if not checkpoint or not checkpoint["edits"]:
                raise HTTPException(409, "The preview expired or is still processing. Check your request.")
            charge = checkpoint["state"] == "dispatched"
            if charge and replay:
                raise HTTPException(409, "Complete the original PDF export first.")
            if not charge:
                hit = cached_download(cache_key)
                if hit:
                    return hit
            job["lease_token"] = checkpoint["lease_token"]
            approved = checkpoint["edits"][0]
            telemetry.label("cache", "checkpoint")
            if "focus_terms" not in approved:
                # Older checkpoints let the model regroup skills. Reuse their
                # verified prose with the original rows, already inline for raw text.
                content = approved["resume"]
                content["skills"] = [] if content.get("source_sections") else profile["resume"].get("skills")
                approved["warnings"] = [note for note in approved["warnings"]
                                        if not note.startswith("Some suggested wording could not be verified.")]
        partial = approved.get("mode") == "verified_partial"
        charge = charge and not partial
        try:
            rendered = render(approved, request)
        except Exception:
            # A failed first export cannot consume credits or leave a 20-minute
            # hold. Keep approved content as the existing free edits-only state.
            if charge:
                recovery = dict(approved, mode="verified_partial",
                                warnings=["Recovered verified changes after export failed. No credits charged."])
                if not timed("db", save_partial, database, owner, job, recovery, checkpointed=True):
                    telemetry.count("release_failed")
            raise
        result = {**rendered, "accepted_edits": approved.get("accepted_edits", 0),
                  "summary_accepted": approved.get("summary_accepted", False), "mode": "verified_partial" if partial else "ai_verified", "job_id": job_id,
                  "resume_id": profile.get("resume_id"), "profile_version": profile.get("revision")}
        if charge:
            verified = {**result, "export_key": export_key, "verified_edits": [approved]}
            if timed("db", transition, database, owner, job, "verified_ready", verified) != "ready":
                raise HTTPException(503, "Could not finalize the export. Please retry the same request.")
            telemetry.count("credit_delta", -3)
        cached_download(cache_key, result)
        return {**result, "charged_credits": 3 if charge else 0, "cached": not fresh}
    finally:
        try:
            timed("redis", lock.release)
        except RedisError:
            telemetry.count("lock_expiry")


def run_tailoring_request(request, database, owner, idempotency_key=None):
    result = _run(request, database, owner, idempotency_key)
    mode = result.get("mode", "unknown")
    telemetry.label("ai_outcome", "cached" if result.get("cached") else mode)
    telemetry.label("result_mode", mode)
    telemetry.label("credits_charged", result.get("charged_credits", 0))
    if result.get("fallback"):
        telemetry.label("fallback", result["fallback"])
    return result
