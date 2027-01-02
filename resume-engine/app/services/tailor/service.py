"""Owner-scoped single generation, checkpoint, offline render and atomic debit."""
import base64
import json
from collections import OrderedDict
from threading import Lock
from time import monotonic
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
from .generation import Changes, apply_proposal, generate, prepare, PROMPT_VERSION
from app.services.ai_gateway import CACHE_FAMILY
from .ingest import flatten, import_text
from .jobs import LEGACY_PROMPTS, claim, digest, job_keys, release_export_hold, transition
from .layout import PAGE_LIMIT
from .profile import ProfileConflict, ProfileNotFound, get_profile
from .contracts import TailorRequest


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
        elif sum(len(result.get(k, "")) for k in ("pdf_base64", "docx_base64", "latex_code", "letter_source")) <= 512_000:
            _downloads[key] = (now + 600, result)
            _downloads.move_to_end(key)
            if len(_downloads) > 16:
                _downloads.popitem(last=False)


def include_letter_source(result, document):
    # Hand the signed-in user the merged rows, independent of template markup.
    # Raw layouts and manually edited files use the current PDF import instead.
    resume = document.get("resume") if isinstance(document, dict) else None
    if result.get("pdf_base64") and isinstance(resume, dict) and resume and not resume.get("source_sections"):
        source = json.dumps(resume, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if len(source) <= 200_000:
            result["letter_source"] = source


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


def export_error(job, message, status=503):
    return HTTPException(status, message + " Retry the saved export for free without another AI request.",
                         headers={"X-Tailor-Job-Id": str(job["job_id"])})


def save_free(database, owner, job, document):
    try:
        if timed("db", release_export_hold, database, owner, job, document):
            telemetry.label("generation_checkpoint_saved", True)
            return
    except Exception:
        # A lost response may mean the update succeeded. Never discard a possible checkpoint.
        pass
    telemetry.count("release_failed")
    raise HTTPException(503, "Could not confirm the saved export. Retry with the same resume and job.")


def new_document(database, owner, job, prepared, redis):
    try:
        resume, sources, data = prepared
        if timed("db", transition, database, owner, job, "hold") != "held":
            raise HTTPException(402, "You need 3 available credits to tailor a resume.")

        def dispatch():
            return timed("db", transition, database, owner, job, "dispatch") == "dispatched"

        proposal = timed("gateway", generate, data, redis, owner, dispatch)
        telemetry.label("ai_outcome", "proposal_received")
    except Exception as error:
        reason = "quota" if getattr(error, "status_code", None) == 429 else "provider"
        timed("db", transition, database, owner, job, "fail", {"reason": reason})
        raise
    try:
        approved = timed("merge", apply_proposal, resume, sources, data, proposal)
    except HTTPException:
        # An unusable proposal cannot be repaired by replaying it.
        timed("db", transition, database, owner, job, "fail", {"reason": "provider"})
        raise
    except Exception:
        telemetry.label("merge_status", "failed")
        telemetry.label("merge_error_code", "merge_exception")
        # Preserve only the schema-checked proposal, bound to this owner and source digest.
        save_free(database, owner, job, {"mode": "proposal", "proposal": proposal.model_dump(exclude_unset=True)})
        raise export_error(job, "The generated edits could not be merged.") from None
    if approved["mode"] == "no_changes":
        save_free(database, owner, job, approved)
    else:
        try:
            saved = rpc(database, "checkpoint_tailor_edits", p_owner=owner, p_job=job["job_id"],
                        p_lease=job["lease_token"], p_edits=[approved])
        except Exception:
            saved = False
        if not saved:
            telemetry.count("checkpoint_write_failed")
            save_free(database, owner, job, approved)
            raise export_error(job, "The first export was interrupted.")
        telemetry.label("generation_checkpoint_saved", True)
    return approved


def matching_source(request, database, owner):
    """Verify the original source, vacancy and live checkpoint before drafting a letter."""
    unavailable = HTTPException(409, "The resume or vacancy changed, or the preview expired. Reopen the original application.")
    if (not request.job_description.strip() or len(request.job_description) > 40000
            or bool(request.resume_id) != bool(request.profile_version)
            or bool(request.resume_id) == bool(request.resume_text.strip())):
        raise unavailable
    source = TailorRequest(resume_text=request.resume_text, resume_id=request.resume_id,
                           profile_version=request.profile_version, job_description=request.job_description)
    try:
        profile = (timed("profile", get_profile, database, owner, str(source.resume_id), source.profile_version)
                   if source.resume_id else timed("import", import_text, source.resume_text))
    except (ProfileConflict, ProfileNotFound, ValueError, RecursionError):
        raise unavailable from None
    key, _ = job_keys(owner, source, digest(profile["source"]), profile.get("revision"),
                      CACHE_FAMILY, PROMPT_VERSION, "6")
    job = rpc(database, "find_tailor_job", p_owner=owner, p_content_key=key)
    if not job or str(job["job_id"]) != str(request.tailor_job_id):
        raise unavailable
    checkpoint = rpc(database, "tailor_render_checkpoint", p_owner=owner, p_job=job["job_id"])
    if not checkpoint or checkpoint["state"] not in {"ready", "expired"} or not checkpoint.get("edits"):
        raise unavailable
    approved = checkpoint["edits"][0]
    if not approved.get("resume"):
        raise unavailable
    return profile, approved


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
    profile_digest = digest(profile["source"])
    content_key, export_key = job_keys(owner, request, profile_digest,
                                        profile.get("revision"), CACHE_FAMILY, PROMPT_VERSION, "6")
    redis = timed("redis", get_redis_client)
    if redis is None:
        raise HTTPException(503, "Tailoring is temporarily unavailable. Please try again later.")
    if request.regenerate_from:
        raise HTTPException(409, "This retry window has expired. Start a new request.")
    if replay:
        job = rpc(database, "find_tailor_job", p_owner=owner, p_content_key=content_key)
        # Existing tabs can still export their saved document after a prompt update.
        for version in LEGACY_PROMPTS:
            if not request.job_id or (job and str(request.job_id) == job["job_id"]):
                break
            previous_key, _ = job_keys(owner, request, profile_digest,
                                       profile.get("revision"), CACHE_FAMILY, version, "6")
            job = rpc(database, "find_tailor_job", p_owner=owner, p_content_key=previous_key)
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
            approved = new_document(database, owner, job, prepared, redis)
            charge = approved["mode"] == "ai"
        else:
            # Reuse an intact PDF after a cold start. Layout changes use the saved document.
            if (request.export_format == "pdf" and job["status"] == "ready"
                    and (not replay or not has_download(owner, job_id))):
                cached = rpc(database, "get_tailor_result", p_owner=owner, p_job=job_id)
                if cached and cached.get("export_key") == export_key:
                    telemetry.label("cache", "database")
                    result = {**cached, "mode": "ai", "verified_edits": [], "charged_credits": 0, "cached": True,
                              "job_id": job_id}
                    if cached.get("verified_edits"):
                        include_letter_source(result, cached["verified_edits"][0])
                    cached_download(cache_key, result)
                    return result
            checkpoint = rpc(database, "tailor_render_checkpoint", p_owner=owner, p_job=job_id)
            if not checkpoint or not checkpoint["edits"]:
                raise HTTPException(409, "The preview expired or is still processing. Check your request.")
            telemetry.label("generation_checkpoint_reused", True)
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
            if approved.get("mode") == "proposal":
                prepared = timed("prepare", prepare, profile, request.job_description)
                proposal = Changes.model_validate(approved["proposal"])
                try:
                    approved = timed("merge", apply_proposal, *prepared, proposal)
                except HTTPException:
                    raise
                except Exception:
                    telemetry.label("merge_status", "failed")
                    telemetry.label("merge_error_code", "merge_exception")
                    raise export_error(job, "The saved edits could not be merged.") from None
        try:
            rendered = render(approved, request)
        except Exception as exc:
            # A failed first export cannot consume credits or leave a 20-minute
            # hold. Keep approved content as the existing free edits-only state.
            if charge:
                save_free(database, owner, job, approved)
            if isinstance(exc, HTTPException):
                raise export_error(job, exc.detail, exc.status_code) from None
            raise export_error(job, "Could not create this export. Try another template.") from None
        result = {**rendered, "accepted_edits": approved.get("accepted_edits", 0),
                  "summary_accepted": approved.get("summary_accepted", False), "skill_edits": approved.get("skill_edits", 0),
                  "mode": approved.get("mode", "ai"), "job_id": job_id,
                  "job_context": approved.get("job_context", {}),
                  "resume_id": profile.get("resume_id"), "profile_version": profile.get("revision")}
        if charge:
            # This RPC checks PDF integrity and performs the debit atomically.
            verified = {**result, "mode": "ai_verified", "export_key": export_key, "verified_edits": [approved]}
            try:
                state = timed("db", transition, database, owner, job, "verified_ready", verified)
            except Exception:
                # The debit might already be committed. Resolve that before releasing any hold.
                checkpoint = rpc(database, "tailor_render_checkpoint", p_owner=owner, p_job=job_id)
                state = checkpoint and checkpoint["state"]
            if state != "ready":
                save_free(database, owner, job, approved)
                raise export_error(job, "Could not finalize the export.")
            telemetry.count("credit_delta", -3)
        include_letter_source(result, approved)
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
    if result.get("cached"):
        telemetry.label("generation_checkpoint_reused", True)
    telemetry.label("ai_outcome", "cached" if result.get("cached") else mode)
    telemetry.label("result_mode", mode)
    telemetry.label("credits_charged", result.get("charged_credits", 0))
    return result
