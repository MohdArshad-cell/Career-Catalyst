"""Run a staged rewrite and return a billable result only after export verification."""
import base64
import subprocess

from app.generator import PreviewError, ResumeGenerator
from .contracts import VerifiedEdit
from .layout import PAGE_LIMIT, budget as layout_budget
from .writing import optimize_skills
from .export_checks import check_pdf, layout_advisories
from .rewrite import generate_patch, prepare_patch
from .validation import merge_verified, verify_patch


def prepare_rewrite(resume, facts, report, template="modern_line", mode="preserve", original_pages=None, *, max_input=4000):
    contact = resume.get("personal_info") or {}
    redactions = [*contact.values(), *(job.get("company") for job in resume.get("experience") or [])]
    redactions.extend((contact.get("fullName") or contact.get("name") or "").split())
    redactions.extend(project.get("name") for project in resume.get("projects") or [])
    redactions.extend(item.get("institution") for item in resume.get("education") or [])
    roles = {}
    for fact in facts:
        if fact.kind == "bullet" and (fact.resume_path or "").startswith("/experience/"):
            job = resume["experience"][int(fact.resume_path.split("/")[2])]
            ongoing = (job.get("endDate") or "").casefold() in {"present", "current"}
            roles[fact.parent_id] = (job.get("role") or "") + (" (current)" if ongoing else " (past)")
    space = layout_budget(resume, template, mode, original_pages)
    return prepare_patch(report, facts, redactions, layout=space, roles=roles, max_input=max_input)


def apply_edits(resume, facts, edits, report):
    approved = merge_verified(resume, facts, {e["id"]: e["text"] for e in edits})
    if approved.get("skills"):
        approved["skills"] = optimize_skills(approved["skills"], report.requirements)
    return approved


def rewrite_preview(*, resume, facts, report, template, client, model, budget, owner,
                    prepared=None, prices=None, before_dispatch=None, persist_edits=None, layout_mode="preserve"):
    prepared = prepared or prepare_rewrite(resume, facts, report, template, layout_mode)
    dispatch_options = {}
    if prices is not None:
        dispatch_options["prices"] = prices
    if before_dispatch is not None:
        dispatch_options["before_dispatch"] = before_dispatch
    status, patch = generate_patch(client, model, prepared, budget, owner, **dispatch_options)
    if not patch:
        return {"status": status}
    accepted, restored = verify_patch(patch, facts, prepared.allowed_ids)
    if not accepted:
        return {"status": "no_verified_edits", "restored": restored}
    edits = []
    for proposal in patch.bullets:
        if proposal.id in accepted:
            source = next(fact for fact in facts if fact.id == proposal.id)
            edits.append(VerifiedEdit(**proposal.model_dump(), original=source.text_value or source.text).model_dump())
    if "summary" in accepted:
        edits.append({"id": "summary", "text": accepted["summary"], "evidence_ids": patch.summary.evidence_ids,
                      "sentence_evidence": patch.summary.sentence_evidence, "original": resume.get("summary") or ""})
    if persist_edits is not None and not persist_edits(edits):
        return {"status": "persistence_failed", "restored": restored}
    approved = apply_edits(resume, facts, edits, report)
    return render_verified_preview(approved, report, template, edits, restored, layout_mode)


def render_verified_preview(approved, report, template, edits, restored, layout_mode="preserve"):
    try:
        generator = ResumeGenerator()
        latex, pdf = generator.render_preview(template, approved)
        pages, _, issues = check_pdf(pdf, approved)
        limit = PAGE_LIMIT.get(layout_mode)
        if limit and pages > limit:
            latex, pdf = generator.render_preview(template, approved, compact=True)
            pages, _, issues = check_pdf(pdf, approved)
            if pages > limit:
                return {"status": "layout_review", "restored": restored, "warnings": [
                    f"Approved content needs {pages} pages. Choose Preserve length or Extended CV."]}
    except PreviewError as error:
        return {"status": "export_failed", "restored": restored, "warnings": [f"PDF unavailable ({error.code})."]}
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError):
        return {"status": "export_failed", "restored": restored}
    if issues:
        return {"status": "export_failed", "restored": restored, "warnings": issues}
    return {
        "status": "verified",
        "mode": "ai_verified",
        "latex_code": latex,
        "pdf_base64": base64.b64encode(pdf).decode("ascii"),
        "verified_edits": edits,
        "restored": restored,
        "report": report.model_copy(update={
            "pdf_text_check": "passed", "formatting_warnings": layout_advisories(pdf, approved),
        }).model_dump(),
    }
