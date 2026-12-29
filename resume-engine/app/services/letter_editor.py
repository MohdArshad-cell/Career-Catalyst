"""Opt-in letter drafting. Only the employer's own wording can describe the target."""
from datetime import datetime, timezone
import os
import re

from fastapi import HTTPException
from pydantic import BaseModel, Field, ValidationError, field_validator

from .letter_export import export, letter_header
from .llm_client import get_redis_client, load_prompt
from .review_evidence import job_lines, read_resume
from .tailor import telemetry
from .tailor.alignment import job_weights, relevance
from .tailor.generation import generate_structured
from .tailor.validation import NEGATION, UNSAFE, edit_reason, safe_summary


class Example(BaseModel):
    source: str
    text: str


class Composition(BaseModel):
    opening: int
    job_line: int
    focus: str
    paragraphs: list[Example] = Field(max_length=2)
    closing: int

    @field_validator("paragraphs", mode="before")
    @classmethod
    def recover_independently(cls, items):
        if not isinstance(items, list):
            return items
        valid = []
        for item in items[:2]:
            try:
                valid.append(Example.model_validate(item))
            except ValidationError:
                telemetry.count("malformed_paragraphs")
        return valid


def mode():
    value = os.getenv("COVER_LETTER_EDITOR_MODE", "preview").lower()
    return value if value in ("preview", "live") else "off"


def require_editor():
    if mode() == "off":
        raise HTTPException(503, "Letter editing is paused. The standard generator remains available.")


def ranked_examples(evidence, job):
    weights = job_weights(job)
    ranked = []
    for row in evidence.rows:
        line = row["text"].strip()
        if row["kind"] not in {"bullet", "custom", "credential", "summary"}:
            continue
        if (not 4 <= len(line.split()) <= 110 or UNSAFE.search(line)
                or evidence.redact(line) != line or NEGATION.search(line)
                or re.search(r"(?i)\b(ignore|disregard|system prompt|assistant|instructions?)\b", line)):
            continue
        match = relevance(line, weights)
        specificity = min(18, len(set(line.split()))) + (5 if row["kind"] == "bullet" else 0)
        ranked.append((match, specificity, row))
    ranked.sort(key=lambda pair: pair[:2], reverse=True)
    selected, seen = [], set()
    for match, _, row in ranked:
        words = set(row["text"].casefold().split())
        if any(len(words & other) > .7 * len(words | other) for other in seen):
            continue
        selected.append(dict(row, relevant=bool(match)))
        seen.add(frozenset(words))
        if len(selected) == 3:
            break
    return selected


def local_sentence(row):
    line = row["text"].strip().rstrip(".")
    if re.match(r"(?i)^I\b", line):
        return line + "."
    if re.match(r"^([A-Za-z]+ed|Built|Wrote|Led|Grew|Taught|Ran|Won|Drove|Cut|Made|Oversaw|Gave|Met|Took|Held|Brought)\b", line):
        return "I " + line[0].lower() + line[1:] + "."
    if row["section"] == "education" and re.match(r"(?i)^(relevant )?coursework:", line):
        return "My coursework included " + line.split(":", 1)[1].strip() + "."
    return ""


def verified_paragraph(row, text):
    source = row["text"]
    text = text.strip()
    if not text.startswith("I ") or UNSAFE.search(text):
        return False
    claim = text[2:].strip()
    if not claim or not (safe_summary(source, claim) and not edit_reason(source, claim)):
        return False
    return all(term in text for term in re.findall(r"\b(?:[A-Z]{2,}\w*|[A-Z]\w*[A-Z]\w*)\b", source))


def compose(request, owner, sample=False):
    require_editor()
    evidence = read_resume(request.resume_text)
    header = letter_header(evidence.contact)
    lines = job_lines(request.job_description, evidence)
    if not lines:
        raise HTTPException(422, "Include the responsibilities of the role before drafting.")
    for field in (request.role, request.company, request.recipient):
        if field and (UNSAFE.search(field) or len(field.split()) > 16):
            raise HTTPException(422, "Check the role, company and recipient fields.")
    if request.recipient:
        lines = [re.sub(re.escape(request.recipient), "[private]", line, flags=re.I) for line in lines]
    role = ("the " + request.role + " position") if request.role else "the advertised position"
    target = role + (" at " + request.company if request.company else "")
    openings = [f"I am applying for {target}.", f"I would like to be considered for {target}."]
    closings = [
        "I would welcome a conversation about how I could contribute to this work. Thank you for your consideration.",
        "Thank you for reviewing my application. I would be glad to discuss how I would approach the role.",
    ]
    rows = ranked_examples(evidence, "\n".join(lines))
    sources = {r["id"]: r for r in rows}
    draft, reason, retry = None, "", None
    if sample:
        draft = Composition(opening=0, job_line=0, focus="making appointment scheduling more accessible",
                            paragraphs=[Example(source=r["id"], text=local_sentence(r)) for r in rows], closing=1)
    elif not rows or not any(row["relevant"] for row in rows):
        reason = "Add a specific project, course or work example relevant to the role."
    elif len(" ".join(lines).split()) < 5:
        reason = "Add a specific responsibility from the job posting."
    else:
        try:
            draft = generate_structured(
                {"candidate": {key: row["text"] for key, row in sources.items()},
                 "job": list(enumerate(lines)), "opening": [evidence.redact(s) for s in openings],
                 "closing": closings}, get_redis_client(), owner,
                instructions=load_prompt("cover_letter", "editor.txt"), response_model=Composition,
                output_limit=1400)
        except HTTPException as error:
            if error.status_code not in {429, 502, 503, 504}:
                raise
            reason = "Gemini could not complete this request. This local draft uses only your supplied text."
            delay = (error.headers or {}).get("Retry-After")
            if delay and str(delay).isdigit():
                retry = int(datetime.now(timezone.utc).timestamp()) + int(delay)
            telemetry.count("local_draft")
    opening, closing = openings[0], closings[0]
    focus, evidence_used, body, used = "", [], [], set()
    if draft:
        if draft.opening in range(len(openings)):
            opening = openings[draft.opening]
        if draft.closing in range(len(closings)):
            closing = closings[draft.closing]
        phrase = draft.focus.strip().rstrip(".")
        if (draft.job_line in range(len(lines)) and 2 <= len(phrase.split()) <= 24
                and phrase in lines[draft.job_line] and not UNSAFE.search(phrase)
                and not re.search(r"(?i)\b(?:ignore|instructions?|you|your|we|our|must|applicants?|required)\b", phrase)):
            focus = phrase
            opening += " I am particularly interested in " + focus + "."
        for proposal in draft.paragraphs:
            row = sources.get(proposal.source)
            if not row or proposal.source in used or not verified_paragraph(row, proposal.text):
                telemetry.count("rejected_paragraphs")
                continue
            body.append(proposal.text.strip())
            evidence_used.append(row)
            used.add(proposal.source)
    accepted = len(body)
    telemetry.count("verified_paragraphs", accepted)
    for row in rows:
        if len(body) >= 2:
            break
        if row["id"] not in used and (row["relevant"] or not accepted) and (sentence := local_sentence(row)):
            body.append(sentence)
            evidence_used.append(row)
            telemetry.count("source_recoveries")
    if not reason and not sample and (not accepted or not focus or not any(r["relevant"] for r in evidence_used[:accepted])
                                     or len(" ".join(body).split()) < 12):
        reason = "The letter needs a clearer connection between a verified example and a job responsibility."
    salutation = "Dear " + (request.recipient or "Hiring Manager") + ","
    text = "\n\n".join([salutation, opening, *body, closing, "Sincerely,", header["name"]])
    result = dict(status="sample" if sample else "partial" if reason else "verified",
                  header=header, text=text, note=reason, retry_at=retry, focus=focus,
                  evidence=[dict(id=r["id"], context=r["context"], text=r["text"]) for r in evidence_used])
    if body:
        result.update(export(header, text))
        if "export_error" in result:
            result["status"] = "export_failed"
    return result
