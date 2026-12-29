"""One redacted request. Assemble contact and dates locally, verify the PDF before publication."""
import base64
from datetime import date
import re

import pymupdf
from fastapi import HTTPException
from pydantic import BaseModel, Field

from app.generator import ResumeGenerator, PreviewError
from app.models import CoverLetterData
from .llm_client import get_redis_client, load_prompt
from .review_evidence import job_lines, read_resume
from .tailor import telemetry
from .tailor.export_checks import normalize
from .tailor.generation import generate_structured
from .tailor.text_profile import EMAIL
from .tailor.validation import (OWNERSHIP, TOOLS, UNSAFE, CREDENTIAL, SPECIALIZED, metric_reason,
                                normalize_aliases, supported_skill)


class Paragraph(BaseModel):
    text: str = Field(min_length=20, max_length=1500)
    sources: list[str] = Field(min_length=1, max_length=8)


class LetterDraft(BaseModel):
    opening: str = Field(min_length=12, max_length=750)
    paragraphs: list[Paragraph] = Field(min_length=1, max_length=2)
    closing: str = Field(min_length=12, max_length=500)


def execute_cover_letter_chain(resume_text: str, job_description: str, *, owner: str):
    evidence = read_resume(resume_text)
    contact = evidence.contact
    name = contact.get("fullName") or contact.get("name") or ""
    if not name or len(name) > 100 or UNSAFE.search(name):
        raise HTTPException(422, "Include your name on the first line or in the resume contact fields.")
    lines = job_lines(job_description, evidence)
    if not lines:
        raise HTTPException(422, "Include the employer's role and responsibilities.")
    facts = {row["id"]: evidence.redact(row["text"]) for row in evidence.rows
             if row["kind"] in {"bullet", "role", "summary", "credential", "skill", "project", "practice", "custom"}}
    if not facts:
        raise HTTPException(422, "Check your resume headings and add a project or work example.")
    entries = {row["id"]: row["entry"] for row in evidence.rows if row["entry"]}
    draft = generate_structured({"candidate": facts, "entries": entries, "job": lines}, get_redis_client(), owner,
                                instructions=load_prompt("cover_letter", "prompt_cover_letter.txt"),
                                response_model=LetterDraft, output_limit=1600)
    body = []
    for paragraph in draft.paragraphs:
        source = "\n".join(facts.get(key, "") for key in paragraph.sources)
        text = paragraph.text.strip()
        claims = normalize_aliases(text)
        names = OWNERSHIP.findall(claims) + TOOLS.findall(claims) + CREDENTIAL.findall(claims) + SPECIALIZED.findall(claims)
        groups = {entries[key] for key in paragraph.sources if key in entries}
        if (not source.strip() or any(key not in facts for key in paragraph.sources)
                or len(groups) > 1
                or UNSAFE.search(text) or metric_reason(source, text, summary=True)
                or any(not supported_skill(word, normalize_aliases(source)) for word in names)):
            telemetry.count("rejected_paragraphs")
            continue
        body.append(text)
    framing = draft.opening + " " + draft.closing
    if (not body or UNSAFE.search(framing)
            or re.search(r"\b(?:I (?:have )?(?:led|built|managed|developed|achieved|owned|reduced|increased)|"
                         r"my (?:experience|expertise|background) (?:with|in)|\d+\+?\s*(?:years?|%))", framing, re.I)
            or metric_reason(" ".join(lines), framing, summary=True)):
        raise HTTPException(422, "Unable to verify the letter against your resume. No credits used.")
    email = contact.get("email") or ""
    letter = CoverLetterData(
        candidate_name=name, date=date.today().strftime("%B %d, %Y"),
        candidate_contact=dict(email=email if EMAIL.fullmatch(email) else "",
                               phone=contact.get("phone") or "", linkedin=contact.get("linkedin") or "",
                               address=contact.get("address") or ""),
        salutation="Dear Hiring Manager,", opening_hook=draft.opening, body_paragraphs=body,
        call_to_action=draft.closing, sign_off="Sincerely,")
    try:
        telemetry.count("renders")
        source, pdf = ResumeGenerator().render_preview("cover_letter", letter.model_dump())
    except PreviewError:
        raise HTTPException(503, "Letter compilation failed. No credits used.") from None
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        rendered = normalize(" ".join(page.get_text() for page in doc))
        if not all(normalize(part) in rendered for part in [name, draft.opening, *body, draft.closing]):
            raise HTTPException(422, "The letter PDF was incomplete. No credits used.")
    telemetry.count("verified_exports")
    return {"latex_code": source, "pdf_base64": base64.b64encode(pdf).decode()}
