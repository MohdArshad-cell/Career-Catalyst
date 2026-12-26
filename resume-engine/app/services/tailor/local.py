"""The zero-provider tailoring pipeline."""
import base64
import subprocess
from functools import partial

from app.generator import PreviewError, ResumeGenerator
from .contracts import EvidenceReport, SourceFact, TailorResult
from .dates import known_employment_months
from .ingest import import_text
from .layout import PAGE_LIMIT
from .export_checks import check_pdf, layout_advisories, normalize
from .matching import match_requirements, rank
from .planner import prioritize, SUPPORTED
from .profile import get_profile
from .requirements import describe, extract_requirements
from .selection import select_profile
from .writing import optimize_skills


def score_content(requirements, text, kind):
    fact = SourceFact(id="current", text=text, kind=kind, source_path="")
    return rank(match_requirements(requirements, [fact]))


def analyze_tailor(request, database, owner):
    requirements = extract_requirements(request.job_description)
    selection_reason = None
    if request.selection_mode == "auto":
        profile, selection_reason = select_profile(database, owner, request.candidate_scope, requirements)
    elif request.resume_id:
        profile = get_profile(database, owner, str(request.resume_id), request.profile_version)
    else:
        profile = import_text(request.resume_text)

    facts = [SourceFact.model_validate(fact) for fact in profile["facts"]]
    matches = match_requirements(requirements, facts, profile["resume"].get("experience"))
    required = [match for match in matches if match.requirement.priority == "required"]
    supported = [match for match in required if match.status in SUPPORTED]
    preferred = [match for match in matches if match.requirement.priority == "preferred"]
    title, domains = describe(request.job_description, requirements)
    report = EvidenceReport(
        requirements=matches, required_total=len(required), job_title=title, domains=domains,
        supported_by_profile=len(supported),
        preferred_total=len(preferred),
        preferred_supported=sum(match.status in SUPPORTED for match in preferred),
        known_employment_months=known_employment_months((profile.get("resume") or {}).get("experience") or []),
    )
    return requirements, profile, facts, report, selection_reason


def run_local_tailor(request, database, owner, *, analysis=None):
    requirements, profile, facts, report, selection_reason = analysis or analyze_tailor(request, database, owner)
    supported = [match for match in report.requirements
                 if match.requirement.priority == "required" and match.status in SUPPORTED]
    common = {"report": report, "resume_id": profile.get("resume_id"),
              "profile_version": profile.get("revision"), "selection_reason": selection_reason}
    if profile["warnings"]:
        return TailorResult(mode="review_required", warnings=profile["warnings"],
                            review_fields=facts, **common)

    report.visible_before = len(supported)
    content, changes = prioritize(profile["resume"], partial(score_content, requirements))
    if content.get("skills"):
        skills = optimize_skills(content["skills"], report.requirements)
        if skills != content["skills"]:
            changes.append("Grouped and prioritized verified skills.")
            content["skills"] = skills
    if request.export_format == "docx":
        from .docx_export import render_docx
        try:
            output = render_docx(content)
        except (OSError, ValueError):
            return TailorResult(mode="review_required", warnings=["Could not verify the DOCX export."], **common)
        return TailorResult(mode="local", docx_base64=base64.b64encode(output).decode("ascii"),
                            changes=changes, **common)
    page_limit = PAGE_LIMIT.get(request.layout_mode)
    try:
        generator = ResumeGenerator()
        latex, pdf = generator.render_preview(request.template_name, content)
        pages, rendered, issues = check_pdf(pdf, content)
        if page_limit and pages > page_limit:
            latex, pdf = generator.render_preview(request.template_name, content, compact=True)
            pages, rendered, issues = check_pdf(pdf, content)
    except PreviewError as error:
        return TailorResult(mode="review_required", warnings=[f"PDF unavailable ({error.code})."], **common)
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError):
        return TailorResult(mode="review_required",
                            warnings=["The preview could not be rendered. Check the template and source."],
                            **common)
    if page_limit and pages > page_limit:
        return TailorResult(mode="review_required",
                            warnings=[f"The resume needs {pages} pages. Choose Preserve length to keep every entry."],
                            **common)

    by_id = {fact.id: fact for fact in facts}
    evidence = [by_id[match.source_id] for match in supported]
    if issues:
        report.pdf_text_check = "review_required"
        return TailorResult(mode="review_required", latex_code=latex, warnings=issues, **common)
    report.visible_after = sum(normalize(fact.text_value or fact.text) in rendered for fact in evidence)
    report.pdf_text_check = "passed"
    report.formatting_warnings = layout_advisories(pdf, content)
    return TailorResult(mode="local", latex_code=latex,
                        pdf_base64=base64.b64encode(pdf).decode("ascii"), changes=changes, **common)
