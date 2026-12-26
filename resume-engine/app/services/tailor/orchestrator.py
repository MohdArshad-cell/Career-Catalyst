"""Run a staged rewrite and return a billable result only after export verification."""
import base64
import subprocess

from app.generator import ResumeGenerator
from .contracts import VerifiedEdit
from .export_checks import check_pdf, layout_advisories
from .rewrite import generate_patch, prepare_patch
from .validation import merge_verified, verify_patch


def prepare_rewrite(resume, facts, report):
    contact = resume.get("personal_info") or {}
    redactions = [*contact.values(), *(job.get("company") for job in resume.get("experience") or [])]
    return prepare_patch(report, facts, redactions)


def rewrite_preview(*, resume, facts, report, template, client, model, budget, owner,
                    prepared=None, prices=None, before_dispatch=None, persist_edits=None):
    prepared = prepared or prepare_rewrite(resume, facts, report)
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
    approved = merge_verified(resume, facts, accepted)
    return render_verified_preview(approved, report, template, edits, restored)


def render_verified_preview(approved, report, template, edits, restored):
    try:
        latex, pdf = ResumeGenerator().render_preview(template, approved)
        _, _, issues = check_pdf(pdf, approved)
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
