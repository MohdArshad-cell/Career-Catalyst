"""Compose the model’s paragraphs with a local header, salutation and signature."""
import re

from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator

from app.models import CoverLetterRequest
from . import ai_gateway
from .letter_export import export, letter_header
from .review_evidence import job_lines, read_resume
from .shared import UNSAFE_MARKUP, load_prompt
from .tailor import telemetry
from .tailor.alignment import job_brief, job_weights, relevance
from .tailor.validation import UNSAFE


class LetterDraft(BaseModel):
    opening: str
    body_paragraphs: list[str] = Field(min_length=1)
    closing: str

    @field_validator("opening", "body_paragraphs", "closing")
    @classmethod
    def plain_text(cls, value):
        for part in value if isinstance(value, list) else [value]:
            if not part.strip() or UNSAFE_MARKUP.search(part):
                raise ValueError("Expected non-empty plain text")
        return value


def ranked_examples(evidence, job):
    weights = job_weights(job)
    ranked = []
    for row in evidence.rows:
        line = row["text"].strip()
        if row["kind"] not in {"bullet", "custom", "credential", "summary", "skill", "role", "project"} and row["section"] != "education":
            continue
        if (not 1 <= len(line.split()) <= 110 or UNSAFE.search(line)
                or evidence.redact(line) != line
                or re.search(r"(?i)\b(ignore|disregard|system prompt|follow instructions|instructions? for)\b", line)):
            continue
        match = relevance(line, weights)
        specificity = min(18, len(set(line.split()))) + (5 if row["kind"] == "bullet" else 0)
        ranked.append((match, specificity, row))
    ranked.sort(key=lambda pair: pair[:2], reverse=True)
    selected, seen = [], set()
    for _, _, row in ranked:
        words = set(row["text"].casefold().split())
        if any(len(words & other) > .7 * len(words | other) for other in seen):
            continue
        selected.append(row)
        seen.add(frozenset(words))
        if len(selected) == 6:
            break
    return selected


def select_job(description, evidence, recipient):
    lines = []
    for raw in job_lines(description, evidence):
        if recipient:
            raw = re.sub(re.escape(recipient), "[private]", raw, flags=re.I)
        for line in re.split(r"(?<=[.!?])\s+", raw):
            if not line or UNSAFE.search(line) or re.search(r"\b(ignore|disregard|system prompt)\b", line, re.I):
                continue
            lines.append(line[:420].strip())
    if not lines:
        raise HTTPException(422, "Include a role and at least one responsibility from the job posting.")
    if len(lines) <= 8:
        return lines
    weights = job_weights(" ".join(row["text"] for row in evidence.bullets[:25]))
    return lines[:1] + sorted(lines[1:], key=lambda s: relevance(s, weights), reverse=True)[:7]


def generate_letter(request, owner, sample=False):
    evidence = read_resume(request.resume_text)
    header = letter_header(evidence.contact)
    for field in (request.role, request.company, request.recipient):
        if field and (UNSAFE.search(field) or len(field.split()) > 16):
            raise HTTPException(422, "Check the role, company and recipient fields.")
    lines = select_job(request.job_description, evidence, request.recipient)
    job = "\n".join(lines)
    rows = ranked_examples(evidence, job)
    telemetry.count("selected_evidence", len(rows))
    if not rows:
        raise HTTPException(422, "Include readable skills, education or work examples. No credits used.")
    role = request.role or job_brief(job).get("role", "")
    target = ("the " + role + " position" if role else "the advertised position")
    if request.company:
        target += " at " + request.company
    if sample:
        # Explicit free demo only. Provider errors always propagate to the caller.
        draft = LetterDraft(
            opening="Maple & Pine’s focus on accessible scheduling drew me to the Design Assistant role.",
            body_paragraphs=["In a course project, I designed an accessible appointment scheduling form. "
                             "I worked with classmates to simplify the booking instructions for patients."],
            closing="I’d welcome the chance to discuss how I could help make booking easier for your patients.")
    else:
        # Keep examples from separate roles or projects distinct without sending
        # the employer names, dates or contact details from the display context.
        entries = {}
        examples = []
        for row in rows:
            label = row["section"]
            if row["entry"]:
                label += " " + str(entries.setdefault(row["entry"], len(entries) + 1))
            examples.append([label, row["text"]])
        draft = ai_gateway.generate(
            service="letter_editor" if request.editor else "cover_letter", owner_id=owner,
            payload={"candidate": examples,
                     "job": lines, "target": evidence.redact(target)},
            instructions=load_prompt("cover_letter", "prompt_cover_letter.txt"),
            response_schema=LetterDraft).data

    salutation = "Dear " + (request.recipient or "Hiring Manager") + ","
    text = "\n\n".join([salutation, draft.opening, *draft.body_paragraphs, draft.closing, "Sincerely,", header["name"]])
    if len(text) > 6000:
        raise HTTPException(502, "The generated letter exceeds the editor limit. No credits charged.")
    files = telemetry.timed("pdf_render", export, header, text)
    exported = bool(files.get("pdf_base64") and files.get("docx_base64"))
    mode = "sample" if sample else "ai"
    telemetry.label("letter_mode", mode)
    telemetry.label("document_complete", exported)
    telemetry.count("final_word_count", len(text.split()))
    return dict(status=mode if exported else "export_failed", mode=mode, complete=exported,
                header=header, text=text, focus=role, **files,
                note="Sample letter." if sample else "AI-generated letter. Review the details and edit before sending.",
                evidence=[dict(id=r["id"], context=r["context"], text=r["text"]) for r in rows])


def execute_cover_letter_chain(resume_text: str, job_description: str, *, owner: str):
    return generate_letter(CoverLetterRequest(resume_text=resume_text, job_description=job_description), owner)
