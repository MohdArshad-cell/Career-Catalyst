"""Compose the model’s paragraphs with a local header, salutation and signature."""
import re

from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator

from app.models import CoverLetterRequest
from . import ai_gateway
from .letter_export import export, letter_header
from .review_evidence import read_resume
from .shared import UNSAFE_MARKUP, load_prompt
from .tailor import telemetry
from .tailor.service import matching_source
from .tailor.job_context import compact_job, job_brief
from .tailor.alignment import job_weights, relevance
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


INSTRUCTION = re.compile(r"\b(ignore|disregard|system prompt|follow instructions|instructions? for)\b", re.I)


def usable(text):
    # Keep literal numeric comparisons such as <5 ms. Reject markup and instructions.
    return not (UNSAFE.search(re.sub(r"[<>](?==?\s*\d)", "", text)) or INSTRUCTION.search(text))


def ranked_examples(evidence, job, brief=None):
    weights = job_weights(job, brief)
    ranked = []
    for row in evidence.rows:
        kind, line = row["kind"], row["text"].strip()
        if kind not in {"bullet", "custom", "credential", "summary", "skill", "role", "project"} and row["section"] != "education":
            continue
        if not line or not usable(line) or evidence.redact(line) != line:
            continue
        # Attach the parent heading to the example, never a neighboring project.
        details = {}
        for key in ("project", "technologies", "role"):
            value = row.get(key)
            if value and usable(value) and evidence.redact(value) == value:
                details[key] = value
        context = " ".join(details.values())
        score = relevance(line, weights) + min(18, relevance(context, weights))
        if kind in {"bullet", "custom"}:
            score += 5 + 10 * bool(re.search(r"\d|[- ]member\b", line, re.I))
        ranked.append((score, dict(row, details=details)))
    ranked.sort(key=lambda pair: -pair[0])

    # Reserve room for independent accomplishments and skills even on dense resumes.
    selected, seen, parents = [], set(), set()

    def add(row):
        identity = " ".join(row["text"].casefold().split())
        if identity not in seen:
            selected.append(row)
            seen.add(identity)
            parents.add(row["entry"])

    for _, row in ranked:
        if row["kind"] in {"bullet", "custom"} and (not row["entry"] or row["entry"] not in parents):
            add(row)
            if len(selected) == 2:
                break
    for kind in ("skill", "custom"):
        match = next((r for score, r in ranked if score and r["kind"] == kind), None)
        if match:
            add(match)
    for _, row in ranked:
        if len(selected) >= 8:
            break
        if row["kind"] in {"project", "role"} and row["id"] in parents:
            continue
        add(row)
    return selected


def candidate_examples(rows):
    examples, groups = [], {}
    for row in rows:
        parent = row["entry"]
        if row["kind"] == "skill":
            parent = "skills"
        if parent and parent in groups:
            groups[parent]["points"].append(row["text"])
            continue
        example = {"section": row["section"], **row["details"], "points": [row["text"]]}
        examples.append(example)
        if parent:
            groups[parent] = example
    return examples


def select_job(description, evidence, recipient):
    if len(description) > 40000:
        raise HTTPException(413, "Keep the job description within 40,000 characters.")
    job = evidence.redact(description)
    if recipient:
        job = re.sub(r"(?<!\w)" + re.escape(recipient) + r"(?!\w)", "[private]", job, flags=re.I)
    brief = job_brief(job)
    target = {k: v for k, v in brief.items() if isinstance(v, str) and usable(v)}
    weights = None
    sections = {}
    # Each section has its own character budget. A long intro or boilerplate cannot
    # displace the vacancy identity or crowd out a short required skills list.
    for key, budget in (("duties", 1050), ("required", 1050), ("preferred", 480), ("context", 650),
                        ("attributes", 360), ("business", 420), ("technologies", 400)):
        lines = []
        for line in brief.get(key, []):
            chunks = re.split(r"(?<=[.!?])\s+", line) if len(line) > budget else [line]
            lines.extend(chunk for chunk in chunks if usable(chunk))
        if len("\n".join(lines)) > budget:
            if weights is None:
                terms = [" ".join(filter(None, (r["text"], r.get("technologies")))) for r in evidence.rows[:60]]
                weights = job_weights("\n".join(terms), {"context": terms})
            lines.sort(key=lambda line: relevance(line, weights), reverse=True)
        for line in lines:
            if budget <= 0:
                break
            if len(line) > budget:
                if key in sections:
                    continue
                # Single long paragraph. Prefer the last complete sentence.
                end = max(line.rfind(mark, 0, budget) for mark in (". ", "! ", "? "))
                line = line[:end + 1] if end > 0 else line[:budget].rsplit(" ", 1)[0]
            sections.setdefault(key, []).append(line)
            budget -= len(line) + 1
    return target, compact_job(sections)


def letter_reference(approved, original, edited_text, job, brief):
    # A revision includes untouched AI wording. Never treat the whole PDF as a
    # user assertion, even when it has been edited and recompiled.
    resume = approved["resume"]
    focus = [term for term in approved.get("focus_terms", [])
             if usable(term) and original.redact(term) == term]
    reference = {"focus": focus}
    summary = resume.get("summary") or ""
    # Carry the tailored order and terminology without repeating generated claims.
    for section, label in (("projects", "project_order"), ("skills", "skill_categories")):
        names = [item.get("name") for item in resume.get(section) or []]
        reference[label] = [name for name in names if name and len(name) <= 90
                            and usable(name) and original.redact(name) == name][:8]
    if not edited_text:
        return {"tailored_reference": reference}
    revision = read_resume(edited_text, letter_context=True)
    # Find explicit wording changes before ranking, so a low-ranked correction
    # cannot be displaced by a high-ranked but unmodified generated point.
    previous = {summary, *(row["text"] for row in original.rows)}
    for section in ("projects", "experience"):
        for item in resume.get(section) or []:
            previous.update(item.get("descriptionPoints") or [])
    for skill in resume.get("skills") or []:
        previous.add(skill.get("value"))
        previous.add(f'{skill.get("name")}: {skill.get("value")}')
    revision.rows = [row for row in revision.rows if row["text"] not in previous
                     and row["kind"] in {"summary", "bullet", "custom", "skill"}
                     and original.redact(row["text"]) == row["text"]]
    revised = ranked_examples(revision, job, brief)
    return {"tailored_reference": reference, "edited_reference": candidate_examples(revised[:3])}


def generate_letter(request, owner, sample=False, *, database=None):
    profile = approved = None
    if request.tailor_job_id:
        profile, approved = matching_source(request, database, owner)
    elif request.resume_id or request.profile_version or request.edited_resume_text:
        raise HTTPException(422, "Choose a matching resume preview first.")
    evidence = telemetry.timed("evidence", read_resume, request.resume_text, letter_context=True, profile=profile)
    header = letter_header(evidence.contact)
    for field in (request.role, request.company, request.recipient):
        if field and (UNSAFE.search(field) or len(field.split()) > 16):
            raise HTTPException(422, "Check the role, company and recipient fields.")
    target, sections = telemetry.timed("job_extraction", select_job, request.job_description,
                                       evidence, request.recipient.strip())
    for key, value in (("role", request.role), ("company", request.company)):
        if value.strip():
            target[key] = evidence.redact(value.strip())
    if not sections and not target.get("role"):
        raise HTTPException(422, "Include a role and at least one responsibility from the job posting.")
    brief = {**target, **sections}
    job = "\n".join([target.get("role", ""), *(line for lines in sections.values() for line in lines)])
    rows = telemetry.timed("selection", ranked_examples, evidence, job, brief)
    telemetry.count("selected_evidence", len(rows))
    if not rows:
        raise HTTPException(422, "Include readable skills, education or work examples. No credits used.")
    role = target.get("role", "")
    if sample:
        # Explicit free demo only. Provider errors always propagate to the caller.
        draft = LetterDraft(
            opening="Maple & Pine’s focus on accessible scheduling drew me to the Design Assistant role.",
            body_paragraphs=["In a course project, I designed an accessible appointment scheduling form. "
                             "I worked with classmates to simplify the booking instructions for patients."],
            closing="I’d welcome the chance to discuss how I could help make booking easier for your patients.")
    else:
        payload = {"candidate": candidate_examples(rows), "job": sections, "target": target}
        if approved:
            payload.update(letter_reference(approved, evidence, request.edited_resume_text, job, brief))
        draft = telemetry.timed("gateway", ai_gateway.generate,
            service="letter_editor" if request.editor else "cover_letter", owner_id=owner,
            payload=payload,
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
