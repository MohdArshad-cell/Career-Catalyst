"""One redacted request. Assemble contact and dates locally, verify the PDF before publication."""
import base64
from datetime import date
import re

import pymupdf
from fastapi import HTTPException
from pydantic import BaseModel, Field, ValidationError, field_validator

from app.generator import ResumeGenerator, PreviewError
from app.models import CoverLetterData
from .shared import load_prompt
from .review_evidence import job_lines, read_resume
from .tailor import telemetry
from .tailor.export_checks import normalize
from . import ai_gateway
from .tailor.text_profile import EMAIL
from .tailor.validation import (UNSAFE, TEAM, NEGATION, QUALIFIER, ROLE, claim_reason, metric_reason, metrics,
                                normalize_aliases, professional_terms, supported_skill, versions)


class Paragraph(BaseModel):
    text: str = Field(min_length=20, max_length=1500)
    sources: list[str] = Field(min_length=1, max_length=8)


class LetterDraft(BaseModel):
    opening: str = Field(min_length=12, max_length=750)
    paragraphs: list[Paragraph] = Field(min_length=1, max_length=2)
    closing: str = Field(min_length=12, max_length=500)

    @field_validator("paragraphs", mode="before")
    @classmethod
    def valid_paragraphs(cls, value):
        if not isinstance(value, list):
            return value
        valid = []
        for item in value[:2]:
            try:
                valid.append(Paragraph.model_validate(item))
            except ValidationError:
                telemetry.count("malformed_paragraphs")
        return valid


def supported_sentence(text, source):
    """Check a factual sentence against one cited entry, independently of prose order."""
    sentence, source = normalize_aliases(text), normalize_aliases(source)
    if (claim_reason(source, sentence) or metric_reason(source, sentence, summary=True)
            or not versions(sentence) <= versions(source)
            or bool(NEGATION.search(source)) != bool(NEGATION.search(sentence))
            or (TEAM.search(source) and not TEAM.search(sentence))):
        return False
    # Unfamiliar product and organization names must also come from that entry.
    names = [w for w in sentence.split()[1:] if w.istitle() and w != "I"]
    names.extend(m[0] for pattern in (QUALIFIER, ROLE) for m in pattern.finditer(sentence))
    if any(not supported_skill(w.strip(".,;:'"), source) for w in names):
        return False
    if any(not supported_skill(term.rstrip("."), source)
           for term in re.findall(r"\b(?:using|via|at)\s+([\w+#.-]+)", sentence, re.I)
           if term.casefold() not in {"a", "an", "the"}):
        return False
    evidence = set(professional_terms(source))
    terms = professional_terms(sentence)
    return len(evidence.intersection(terms)) >= 2 and all(
        word in evidence for word in terms if word.endswith("ed") or word.isdigit() or word in {"built", "wrote", "led"})


def framing(text, job):
    """An invitation or motivation can reference the job, never supply career facts."""
    text = text.strip()
    if not text or UNSAFE.search(text) or metrics(text) or re.search(r"[.!?]\s+", text):
        return False
    if not text.lower().startswith(("i am applying", "i'm applying", "i am interested", "i'm interested",
                                   "i am drawn", "i would", "i look forward", "thank you", "i welcome",
                                   "this experience would", "this opportunity", "i am excited")):
        return False
    if re.search(r"\b(?:I (?:have|was|previously)|my (?:experience|expertise|background)|\w+ed at|"
                 r"certified|licensed|led|built|managed|owned|achieved|earned)\b", text, re.I):
        return False
    if any(not supported_skill(name.strip(",."), job) for name in text.split()[1:]
           if name.istitle() and name != "I"):
        return False
    return not claim_reason(normalize_aliases(job), normalize_aliases(text))


def verified_paragraph(sources, text, job):
    """Keep independent supported sentences. Interest alone is never a paid example."""
    accepted = []
    factual = False
    for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
        if not sentence or UNSAFE.search(sentence):
            continue
        if framing(sentence, job):
            accepted.append(sentence)
        elif any(supported_sentence(sentence, source) for source in sources):
            accepted.append(sentence)
            factual = True
        else:
            telemetry.count("rejected_letter_sentences")
    return " ".join(accepted) if factual else ""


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
    job = "\n".join(lines)
    draft = ai_gateway.generate(service="cover_letter", payload={"candidate": facts, "entries": entries, "job": lines}, owner_id=owner,
                                instructions=load_prompt("cover_letter", "prompt_cover_letter.txt"),
                                response_schema=LetterDraft).data
    body = []
    for paragraph in draft.paragraphs:
        sources = [facts[key] for key in paragraph.sources if key in facts]
        text = verified_paragraph(sources, paragraph.text, job)
        if not text or text in body:
            telemetry.count("rejected_paragraphs")
            continue
        body.append(text)
    if not body:
        raise HTTPException(422, "Unable to verify the letter against your resume. No credits used.")
    if not framing(draft.opening, job):
        draft.opening = "I am applying for the advertised position."
    if not framing(draft.closing, job):
        draft.closing = "Thank you for considering my application. I would welcome a conversation about the role."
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
