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
from .generation import (apply_proposal, generate, local_match, prepare,
                         NoImprovement, ProviderUnavailable, PROMPT_VERSION)
from .ingest import import_text
from .jobs import claim, digest, job_keys, transition
from .layout import PAGE_LIMIT
from .profile import get_profile


# Keep verified downloads in this worker only. Every lookup still requires an
# owner-checked job claim or a live render checkpoint. Never cache pending edits.
_downloads = OrderedDict()
_downloads_lock = Lock()


def cached_download(key, result=None, *, free_document=None):
    now = monotonic()
    with _downloads_lock:
        while _downloads and next(iter(_downloads.values()))[0] <= now:
            _downloads.popitem(last=False)
        if result is None:
            entry = _downloads.get(key)
            if entry and entry[1] is not None:
                telemetry.count("export_cache_hits")
                return {**entry[1], "charged_credits": 0, "cached": True}
        else:
            if sum(len(result.get(k, "")) for k in ("pdf_base64", "docx_base64", "latex_code")) > 512_000:
                if not free_document:
                    return
                result = None  # retain the smaller verified wording for other formats
            _downloads[key] = (now + 600, result, free_document)
            _downloads.move_to_end(key)
            if len(_downloads) > 16:
                _downloads.popitem(last=False)


def has_download(owner, job_id):
    with _downloads_lock:
        return any(key[:2] == (owner, job_id) and expires > monotonic()
                   for key, (expires, _, _) in _downloads.items())


def cached_free_document(owner, job_id):
    """Reuse verified wording across formats without putting resume content in Redis."""
    with _downloads_lock:
        return next((doc for key, (expires, _, doc) in _downloads.items()
                     if doc and key[:2] == (owner, job_id) and expires > monotonic()), None)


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
        approved = apply_proposal(resume, sources, data, proposal)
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


def free_export(profile, request, owner, job_id, export_key, *, outage=False, partial=None):
    """Deliver eligible wording even when the verified gains don't justify a debit."""
    key = (owner, job_id, export_key, request.export_format)
    hit = cached_download(key)
    if hit:
        return hit
    if outage:
        document = local_match(profile, request.job_description)
        message = ("Gemini was unavailable. This free version uses your original wording and "
                   "prioritizes job matches where possible. No credits were charged. "
                   "For an AI rewrite, go back to inputs and try again after one minute.")
        telemetry.count("provider_fallback")
    elif partial:
        document = partial
        message = "We kept the verified edits and preserved the remaining details. No credits were charged."
    else:
        document = local_match(profile, request.job_description, clarify=True)
        if document["clarified"]:
            message = "We clarified long bullets locally and prioritized job matches. No credits were charged."
        else:
            message = "We kept your original wording and prioritized job matches where possible. No credits were charged."
    result = {**render(document, request), "mode": "verified_partial" if partial else "local_match", "job_id": job_id,
              "resume_id": profile.get("resume_id"), "profile_version": profile.get("revision"),
              "charged_credits": 0, "cached": False}
    result["warnings"].insert(0, message)
    cached_download(key, result, free_document=partial)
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
        outage = original_id.startswith("outage:")
        has_partial = original_id.startswith("partial:")
        original_id = original_id.removeprefix("outage:").removeprefix("partial:")
        if not request.job_id or str(request.job_id) == original_id:
            partial = cached_free_document(owner, original_id) if has_partial else None
            if has_partial and partial is None:
                if replay:
                    raise HTTPException(409, "The free preview expired. Return to inputs to generate a new one.")
                # A duplicate may arrive before the first PDF finished verification.
                try:
                    if redis.exists(f"tailor:render:{original_id}"):
                        raise HTTPException(409, "Your resume is already being prepared. Please wait.")
                except RedisError:
                    raise HTTPException(503, "Could not check the previous result. Please try again later.") from None
            return free_export(profile, request, owner, original_id, export_key,
                               outage=outage, partial=partial)
    if replay:
        job = rpc(database, "find_tailor_job", p_owner=owner, p_content_key=content_key)
        if request.job_id and (not job or job["status"] == "failed" or str(request.job_id) != job["job_id"]):
            # Keep a free preview exportable after the short provider cooldown,
            # even if an explicit new generation has since replaced the failed job.
            try:
                if redis.get(f"tailor:outage:{content_key}:{request.job_id}"):
                    return free_export(profile, request, owner, str(request.job_id), export_key, outage=True)
            except RedisError:
                raise HTTPException(503, "Could not check the previous result. Please try again later.") from None
        if not job or (request.job_id and str(request.job_id) != job["job_id"]):
            raise HTTPException(409, "This preview is unavailable. Check the original resume and job.")
    else:
        payload = request.model_dump(mode="json")
        job = claim(database, owner, content_key, idempotency_key or str(uuid4()), payload)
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
            except (NoImprovement, ProviderUnavailable) as error:
                # new_document released the hold. Never checkpoint or debit a local result.
                outage = isinstance(error, ProviderUnavailable)
                try:
                    if outage:
                        redis.set(original_key, f"outage:{job_id}", ex=60)
                        redis.set(f"tailor:outage:{content_key}:{job_id}", "1", ex=1200)
                    elif error.document:
                        redis.set(original_key, f"partial:{job_id}", ex=600)
                    else:
                        redis.set(original_key, job_id, ex=1200)
                except RedisError:
                    telemetry.count("original_cache_failed")
                return free_export(profile, request, owner, job_id, export_key, outage=outage,
                                   partial=None if outage else error.document)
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
        result = {**render(approved, request), "mode": "ai_verified", "job_id": job_id,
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
