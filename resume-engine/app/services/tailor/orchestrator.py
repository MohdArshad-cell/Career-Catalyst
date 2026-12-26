"""Run a staged rewrite and return a billable result only after export verification."""
import base64
import subprocess

from app.generator import ResumeGenerator
from .contracts import VerifiedEdit
from .export_checks import check_pdf
from .rewrite import generate_patch, prepare_patch
from .validation import merge_verified, verify_patch


def rewrite_preview(*, resume, facts, report, template, client, model, budget, owner):
    contact = resume.get("personal_info") or {}
    redactions = [*contact.values(), *(job.get("company") for job in resume.get("experience") or [])]
    prepared = prepare_patch(report, facts, redactions)
    status, patch = generate_patch(client, model, prepared, budget, owner)
    if not patch:
        return {"status": status}
    accepted, restored = verify_patch(patch, facts, prepared.allowed_ids)
    if not accepted:
        return {"status": "no_verified_edits", "restored": restored}
    approved = merge_verified(resume, facts, accepted)
    try:
        latex, pdf = ResumeGenerator().render_preview(template, approved)
        _, _, issues = check_pdf(pdf, approved)
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError):
        return {"status": "export_failed", "restored": restored}
    if issues:
        return {"status": "export_failed", "restored": restored, "warnings": issues}
    edits = []
    for proposal in patch.bullets:
        if proposal.id in accepted:
            source = next(fact for fact in facts if fact.id == proposal.id)
            edits.append(VerifiedEdit(**proposal.model_dump(), original=source.text_value or source.text).model_dump())
    if "summary" in accepted:
        edits.append({"id": "summary", "text": approved["summary"], "original": resume.get("summary") or ""})
    return {
        "status": "verified",
        "mode": "ai_verified",
        "latex_code": latex,
        "pdf_base64": base64.b64encode(pdf).decode("ascii"),
        "verified_edits": edits,
        "restored": restored,
        "report": report.model_copy(update={"pdf_text_check": "passed"}).model_dump(),
    }
