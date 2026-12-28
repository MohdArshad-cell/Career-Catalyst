"""Owner-scoped single generation, checkpoint, offline render and atomic debit."""
import base64
from collections import OrderedDict
from threading import Lock
from time import monotonic
from uuid import uuid4

from fastapi import HTTPException
from redis.exceptions import RedisError

from app.config import TAILOR_MODEL, TAILOR_REMOTE_ALLOWED, TAILOR_ATOMIC_CREDITS_ENABLED
from app.generator import ResumeGenerator, PreviewError
from app.services.llm_client import get_redis_client
from . import telemetry
from .docx_export import render_docx
from .emphasis import Emphasis
from .export_checks import check_pdf
from .generation import (apply_proposal, generate, local_match, prepare, DailyRequestLimit,
                         NoImprovement, ProviderUnavailable, PROMPT_VERSION)
from .ingest import import_text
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
        return {"docx_base64": base64.b64encode(render_docx(content, emphasis=emphasis)).decode(), "warnings": notes}
    generator = ResumeGenerator()
    limit = PAGE_LIMIT.get(request.layout_mode)
    if request.layout_mode == "preserve":
        limit = request.original_pages
    try:
        source, pdf = generator.render_preview(request.template_name, content, emphasis=emphasis)
        pages, _, issues = telemetry.timed("verify_pdf", check_pdf, pdf, content)
        if limit and pages > limit and (pages == limit + 1 or issues):
            try:
                compact, smaller = generator.compile_preview(generator.compact_source(source), single_pass=True)
                count, _, problems = telemetry.timed("verify_pdf", check_pdf, smaller, content)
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
    return database.rpc(name, params).execute().data


def new_document(request, database, owner, job, profile, redis):
    try:
        resume, sources, data = prepare(profile, request.job_description)
        if transition(database, owner, job, "hold") != "held":
            raise HTTPException(402, "You need 3 available credits to tailor a resume.")

        def dispatch():
            return transition(database, owner, job, "dispatch") == "dispatched"

        proposal = generate(data, redis, owner, dispatch)
        try:
            approved = apply_proposal(resume, sources, data, proposal)
        except NoImprovement as error:
            if not error.document:
                raise
            # Only independently validated, below-price improvements reach this branch.
            approved = dict(error.document, mode="verified_partial")
            approved["warnings"] = ["Partial AI tailoring. Verified improvements kept at no charge."]
            if not save_partial(database, owner, job, approved):
                raise HTTPException(503, "Could not save your partial result. No credits were charged.")
            return approved
    except Exception as error:
        reason = "quota" if getattr(error, "status_code", None) == 429 else "provider"
        if getattr(error, "status_code", None) in {422, 502}:
            reason = "validation"
        transition(database, owner, job, "fail", {"reason": reason})
        raise
    if not rpc(database, "checkpoint_tailor_edits", p_owner=owner, p_job=job["job_id"],
               p_lease=job["lease_token"], p_edits=[approved]):
        raise HTTPException(503, "Could not save the verified changes. Please check your connection.")
    return approved


def free_export(profile, request, owner, job_id, export_key, *, fallback=""):
    """Deliver eligible wording even when the verified gains don't justify a debit."""
    # A pre-dispatch quota refusal can reuse the same job ID after reset.
    key = (owner, job_id, export_key, request.export_format, fallback)
    hit = cached_download(key)
    if hit:
        return hit
    document = local_match(profile, request.job_description)
    if document["mode"] == "original":
        message = "Original wording retained. No verified rewrite was available."
    elif document["clarified"]:
        message = "Locally optimized. We clarified bullets and prioritized relevant experience."
    else:
        message = "Locally optimized. We prioritized job matches and kept your original wording."
    if fallback == "daily":
        telemetry.count("daily_limit_fallback")
        message = "Daily AI request limit reached. " + message + " AI tailoring resets at midnight Pacific time."
    elif fallback == "outage":
        telemetry.count("provider_fallback")
        message = "Gemini was unavailable. " + message + " You can retry AI tailoring in one minute."
    message += " No credits were charged."
    result = {**render(document, request), "mode": document["mode"], "job_id": job_id,
              "resume_id": profile.get("resume_id"), "profile_version": profile.get("revision"),
              "charged_credits": 0, "cached": False}
    result["warnings"].insert(0, message)
    cached_download(key, result)
    return result


def run_tailoring_request(request, database, owner, idempotency_key=None):
    if request.local_only:
        # Older clients explicitly prohibit remote processing.
        profile = (get_profile(database, owner, str(request.resume_id), request.profile_version)
                   if request.resume_id else import_text(request.resume_text))
        if profile["warnings"]:
            raise HTTPException(422, "Check the source text before local export.")
        return {**render(profile, request), "mode": "local", "charged_credits": 0}
    if not request.processing_consent:
        raise HTTPException(422, "Confirm that Gemini may process your resume and job description.")

    replay = request.job_id or request.review_only or request.export_format == "docx"
    if not replay and not (TAILOR_REMOTE_ALLOWED and TAILOR_ATOMIC_CREDITS_ENABLED):
        raise HTTPException(503, "AI tailoring is disabled. Please contact the site administrator.")
    profile = (get_profile(database, owner, str(request.resume_id), request.profile_version)
               if request.resume_id else import_text(request.resume_text))
    content_key, export_key = job_keys(owner, request, digest(profile["source"]),
                                        profile.get("revision"), TAILOR_MODEL, PROMPT_VERSION, "5")
    redis = get_redis_client()
    if redis is None:
        raise HTTPException(503, "Tailoring is temporarily unavailable. Please try again later.")
    # A no-change job releases its hold and has no billable checkpoint. Remember
    # just its ID for the export window so repeats cannot spend another request.
    original_key = f"tailor:original:{content_key}"
    try:
        original_id = redis.get(original_key)
    except RedisError:
        raise HTTPException(503, "Could not check the previous result. Please try again later.") from None
    if isinstance(original_id, bytes):
        original_id = original_id.decode("ascii")
    if original_id:
        fallback, _, original_id = original_id.rpartition(":")
        # Old daily previews also have a job-scoped marker below. A new
        # submission must recheck capacity, not replay a stale quota refusal.
        if fallback != "daily" and (not request.job_id or str(request.job_id) == original_id):
            return free_export(profile, request, owner, original_id, export_key, fallback=fallback)
    if replay:
        job = rpc(database, "find_tailor_job", p_owner=owner, p_content_key=content_key)
        if request.job_id and (not job or job["status"] == "failed" or str(request.job_id) != job["job_id"]):
            # Keep a free preview exportable after the short provider cooldown,
            # even if an explicit new generation has since replaced the failed job.
            try:
                marker = redis.get(f"tailor:outage:{content_key}:{request.job_id}")
                if marker:
                    fallback = "daily" if marker in ("daily", b"daily") else "outage"
                    return free_export(profile, request, owner, str(request.job_id), export_key, fallback=fallback)
            except RedisError:
                raise HTTPException(503, "Could not check the previous result. Please try again later.") from None
        if not job or (request.job_id and str(request.job_id) != job["job_id"]):
            raise HTTPException(409, "This preview is unavailable. Check the original resume and job.")
    else:
        payload = request.model_dump(mode="json")
        job = claim(database, owner, content_key, idempotency_key or str(uuid4()), payload)
    if not replay and job and job["status"] == "failed" and job.get("failure_reason") == "quota":
        # An identical idempotency key may only replay the existing free preview.
        try:
            marker = redis.get(f"tailor:outage:{content_key}:{job['job_id']}")
        except RedisError:
            raise HTTPException(503, "Could not check the previous result. Please try again later.") from None
        if marker in ("daily", b"daily"):
            return free_export(profile, request, owner, job["job_id"], export_key, fallback="daily")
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
    if not lock.acquire(blocking=False):
        raise HTTPException(409, "Your resume is already being prepared. Please wait.")
    try:
        fresh = job["status"] == "claimed" and not replay
        charge = fresh
        if fresh:
            try:
                approved = new_document(request, database, owner, job, profile, redis)
            except (NoImprovement, ProviderUnavailable, DailyRequestLimit) as error:
                # new_document released the hold. Never checkpoint or debit a local result.
                fallback, ttl = "", 1200
                if isinstance(error, DailyRequestLimit):
                    fallback = "daily"
                elif isinstance(error, ProviderUnavailable):
                    fallback, ttl = "outage", 60
                try:
                    if fallback != "daily":
                        redis.set(original_key, f"{fallback}:{job_id}" if fallback else job_id, ex=ttl)
                    if fallback:
                        redis.set(f"tailor:outage:{content_key}:{job_id}", fallback, ex=1200)
                except RedisError:
                    telemetry.count("original_cache_failed")
                return free_export(profile, request, owner, job_id, export_key, fallback=fallback)
        else:
            # Recover the original verified PDF after a cold start. A normal
            # template switch only needs the smaller approved-edits checkpoint.
            if (request.export_format == "pdf" and job["status"] == "ready"
                    and (not replay or not has_download(owner, job_id))):
                cached = rpc(database, "get_tailor_result", p_owner=owner, p_job=job_id)
                if cached and cached.get("export_key") == export_key:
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
            if "focus_terms" not in approved:
                # Older checkpoints let the model regroup skills. Reuse their
                # verified prose with the original rows, already inline for raw text.
                content = approved["resume"]
                content["skills"] = [] if content.get("source_sections") else profile["resume"].get("skills")
                approved["warnings"] = [note for note in approved["warnings"]
                                        if not note.startswith("Some suggested wording could not be verified.")]
        partial = approved.get("mode") == "verified_partial"
        charge = charge and not partial
        result = {**render(approved, request), "mode": "verified_partial" if partial else "ai_verified", "job_id": job_id,
                  "resume_id": profile.get("resume_id"), "profile_version": profile.get("revision")}
        if charge:
            verified = {**result, "export_key": export_key, "verified_edits": [approved]}
            if transition(database, owner, job, "verified_ready", verified) != "ready":
                raise HTTPException(503, "Could not finalize the export. Please retry the same request.")
            telemetry.count("credit_delta", -3)
        cached_download(cache_key, result)
        return {**result, "charged_credits": 3 if charge else 0, "cached": not fresh}
    finally:
        try:
            lock.release()
        except RedisError:
            telemetry.count("lock_expiry")
