"""One letter request, with per-sentence evidence and local recovery for both views."""
import re
from time import time

from fastapi import HTTPException
from pydantic import BaseModel, Field, PrivateAttr, ValidationError, model_validator

from app.models import CoverLetterRequest
from . import ai_gateway
from .letter_export import export, letter_header
from .review_evidence import job_lines, read_resume
from .shared import load_prompt
from .tailor import telemetry
from .tailor.alignment import job_brief, job_weights, relevance
from .tailor.validation import (NEGATION, UNSAFE, claim_reason, concepts, facts, metric_reason, metrics,
                                normalize_aliases, relationship_reason, supported_skill, versions)


class Sentence(BaseModel):
    paragraph: int = Field(strict=True, ge=1, le=2)
    source: str = Field(min_length=1, max_length=150)
    text: str = Field(min_length=5, max_length=600)


class LetterDraft(BaseModel):
    opening: str
    sentences: list[Sentence]
    closing: str
    _malformed: int = PrivateAttr(default=0)

    @model_validator(mode="wrap")
    @classmethod
    def valid_items(cls, value, handler):
        items = value.get("sentences") if isinstance(value, dict) else None
        if not isinstance(items, list):
            return handler(value)
        valid = []
        for item in items[:12]:
            try:
                valid.append(Sentence.model_validate(item))
            except ValidationError:
                telemetry.count("malformed_sentences")
        # A missing opening or closing must not discard sound body sentences.
        draft = handler(dict(value, sentences=valid, opening=value.get("opening") or "",
                             closing=value.get("closing") or ""))
        draft._malformed = len(items) - len(valid)
        return draft


def ranked_examples(evidence, job):
    weights = job_weights(job)
    ranked = []
    for row in evidence.rows:
        line = row["text"].strip()
        if row["kind"] not in {"bullet", "custom", "credential", "summary"} and row["section"] != "education":
            continue
        if (not 3 <= len(line.split()) <= 110 or UNSAFE.search(line)
                or evidence.redact(line) != line or NEGATION.search(line)
                or re.search(r"(?i)\b(ignore|disregard|system prompt|follow instructions|instructions? for)\b", line)):
            continue
        if not local_sentence(row):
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
        if len(selected) == 6:
            break
    return selected


def local_sentence(row):
    line = row["text"].strip().rstrip(".")
    if row["section"] == "education" and re.match(r"(?i)^(relevant )?coursework:", line):
        return "My coursework included " + line.split(":", 1)[1].strip() + "."
    if re.match(r"(?i)^responsible for ", line):
        return "I was responsible for " + line[16:] + "."
    if row["kind"] == "summary" and re.match(r"(?i)^experienced in ", line):
        return "I am " + line[0].lower() + line[1:] + "."
    if re.match(r"(?i)^I\b", line):
        return line + "."
    if re.match(r"^([A-Za-z]+ed|Built|Wrote|Led|Grew|Taught|Ran|Won|Drove|Cut|Made|Oversaw|Gave|Met|Took|Held|Brought)\b", line, re.I):
        return "I " + line[0].lower() + line[1:] + "."
    if row["kind"] == "bullet" and re.match(r"^(Build|Develop|Maintain|Manage|Review|Support|Prepare|Test|Design|Coordinate|Analyze)\b", line):
        return "I " + line[0].lower() + line[1:] + "."
    if row["kind"] == "bullet" and re.match(r"^[A-Za-z]+ing\s", line):
        return "My work included " + line[0].lower() + line[1:] + "."
    return ""


def canonical(text):
    """Normalize narrative voice and action equivalents before comparing attached facts."""
    text = normalize_aliases(text.strip())
    text = re.sub(r"^I (?:also |have |previously )?", "", text, flags=re.I)
    text = re.sub(r"^(Using|With) ([^,]+), I (.+?)[.]?$", r"\3 using \2", text, flags=re.I)
    text = re.sub(r"^(.+?) (?:was|were) (\w+) by me\b", r"\2 \1", text, flags=re.I)
    text = re.sub(r"\b(?:fixed|resolved|corrected)(?= (?:\w+ ){0,2}(?:bugs?|defects?|issues?|errors?)\b)",
                  "resolved", text, flags=re.I)
    return re.sub(r"\b(?:wrote|created|developed|authored)(?= (?:\w+ ){0,3}(?:queries|query|reports?|scripts?|documentation)\b)",
                  "wrote", text, flags=re.I)


def rejection(text, source):
    if UNSAFE.search(text) or len(text.split()) < 3 or re.search(r"[.!?]\s+", text):
        return "format"
    before, after = canonical(source), canonical(text)
    if len(after.split()) < 2:
        return "incomplete"
    if not versions(after) <= versions(before):
        return "version"
    reason = claim_reason(before, after) or metric_reason(before, after, summary=True)
    if reason:
        return reason
    # Each action and its objects, quantities and contribution level must come
    # from one cited fact. Allow a subset without borrowing from adjacent rows.
    original = facts(before)
    reason = relationship_reason(before, after, summary=True, claims=original)
    if reason:
        return reason
    # A tool is not the deliverable. "Built services using Redis" cannot
    # become "I built Redis" merely because Redis occurs in the same row.
    def same_task(old, new):
        if old.action != new.action:
            return False
        core = re.split(r"\s+(?:using|via|with|in|for|at|on|to|by)\s+", old.text, maxsplit=1, flags=re.I)[0]
        objects = concepts(core)[1:]
        return not objects or objects[-1] in new.anchors

    proposed = facts(after)
    if not proposed or any(not any(same_task(old, new) for old in original) for new in proposed):
        return "task"
    return None


def supported_sentence(text, source):
    return not rejection(text, source)


def framing(text, job):
    """Only prospective interest and invitations may rely on the job description."""
    text = text.strip()
    if not text or len(text.split()) > 48 or UNSAFE.search(text) or metrics(text) or re.search(r"[.!?]\s+", text):
        return False
    if not text.lower().startswith(("i am applying", "i'm applying", "i am interested", "i'm interested",
                                   "i am drawn", "i would", "i look forward", "thank you", "i welcome",
                                   "this experience would", "this opportunity", "i am excited")):
        return False
    if re.search(r"\b(?:I (?:have|was|previously)|my (?:experience|expertise|background|successful|proven)|\w+ed at|"
                 r"certified|licensed|led|built|managed|owned|achieved|earned|years?|clients?|"
                 r"previous|prior|former|previously|expertise|career|certification|record|"
                 r"after|having|worked|bringing|bring|since|during)\b", text, re.I):
        return False
    if any(not supported_skill(name.strip(",."), job) for name in text.split()[1:]
           if name.istitle() and name != "I"):
        return False
    return not claim_reason(normalize_aliases(job), normalize_aliases(text))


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


def recover(draft, rows, job):
    sources = {r["id"]: r for r in rows}
    groups = {1: [], 2: []}
    links, used, rejected = {}, {}, {}
    proposals = draft.sentences if draft else []
    rejected_count = draft._malformed if draft else 0
    telemetry.count("proposed_sentences", len(proposals) + rejected_count)
    telemetry.count("rejected_letter_sentences", rejected_count)
    telemetry.count("letter_reject_malformed", rejected_count)
    for item in proposals:
        text = item.text.strip()
        row = sources.get(item.source)
        if item.source == "job":
            if framing(text, job) and item.paragraph not in links:
                links[item.paragraph] = text
                telemetry.count("accepted_sentences")
                continue
            reason = "framing"
        elif not row:
            telemetry.count("invalid_source_ids")
            reason = "source"
        elif item.source in used:
            reason = "duplicate"
        else:
            reason = rejection(text, row["text"])
        if reason:
            rejected_count += 1
            telemetry.count("rejected_letter_sentences")
            telemetry.count("letter_reject_" + reason)
            if row:
                rejected[item.source] = item.paragraph
            continue
        used[item.source] = row
        groups[item.paragraph].append(text)
        telemetry.count("accepted_sentences")

    accepted = len(used)
    if not accepted:
        # Keep the strongest cited example per paragraph when all proposals failed.
        best = {}
        for key in sources:
            if key in rejected:
                best.setdefault(rejected[key], key)
        rejected = {key: group for group, key in best.items()}
    for key, group in rejected.items():
        if key not in used:
            groups[group].append(local_sentence(sources[key]))
            used[key] = sources[key]
            telemetry.count("source_recoveries")
    for group in groups:
        if not groups[group]:
            row = next((r for r in rows if r["id"] not in used), None)
            if row:
                groups[group].append(local_sentence(row))
                used[row["id"]] = row
                telemetry.count("source_recoveries")
        if groups[group] and group in links and accepted:
            groups[group].append(links[group])
    body = [" ".join(items) for items in groups.values() if items]
    if not body:
        raise HTTPException(422, "Add a concrete project, internship, coursework or work example to your resume.")
    recovered = rejected_count or len(used) > accepted or not any(row["relevant"] for row in used.values())
    mode = "local" if not accepted else "partial" if recovered else "verified"
    return body, list(used.values()), mode


def generate_letter(request, owner, sample=False):
    for key in ("selected_evidence", "proposed_sentences", "accepted_sentences", "rejected_letter_sentences",
                "invalid_source_ids", "source_recoveries", "provider_ms", "validation_ms", "pdf_render_ms"):
        telemetry.count(key, 0)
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
        raise HTTPException(422, "Add a specific work, project or internship bullet such as “Created SQL queries”, "
                                 "or list relevant coursework under Education. No credits used.")
    role = request.role or job_brief(job).get("role", "")
    target = ("the " + role + " position" if role else "the advertised position")
    if request.company:
        target += " at " + request.company
    opening = f"I am applying for {target}."
    closing = "I would welcome a conversation about how I could contribute to this work. Thank you for your consideration."
    draft, retry, reason = None, None, ""
    if not sample:
        try:
            draft = ai_gateway.generate(
                service="letter_editor" if request.editor else "cover_letter", owner_id=owner,
                payload={"candidate": {r["id"]: r["text"] for r in rows},
                         "sections": {r["id"]: r["section"] for r in rows}, "job": lines,
                         "target": evidence.redact(target)},
                instructions=load_prompt("cover_letter", "prompt_cover_letter.txt"),
                response_schema=LetterDraft).data
        except HTTPException as error:
            if error.status_code not in {429, 502, 503, 504}:
                raise
            reason = error.detail if isinstance(error, ai_gateway.GatewayError) else "Gemini could not complete this draft."
            delay = (error.headers or {}).get("Retry-After")
            if delay and str(delay).isdigit():
                retry = int(time()) + int(delay)

    body, used, mode = telemetry.timed("validation", recover, draft, rows, job)
    if sample:
        mode = "sample"
    elif mode == "local":
        reason = ((reason or "No AI examples could be verified.") + " This draft uses your resume wording.")
    else:
        if framing(draft.opening, job + "\n" + target) and (
                not request.company or request.company.casefold() in draft.opening.casefold()):
            opening = draft.opening.strip()
        if framing(draft.closing, job):
            closing = draft.closing.strip()
        if mode == "partial":
            reason = "We kept supported wording. Review the recovered details and their connection to this role."

    salutation = "Dear " + (request.recipient or "Hiring Manager") + ","
    text = "\n\n".join([salutation, opening, *body, closing, "Sincerely,", header["name"]])
    result = dict(status="partial" if request.editor and mode == "local" else mode,
                  mode=mode, header=header, text=text, note=reason, retry_at=retry, focus=role,
                  evidence=[dict(id=r["id"], context=r["context"], text=r["text"]) for r in used])
    telemetry.label("letter_mode", mode)
    result.update(telemetry.timed("pdf_render", export, header, text))
    if not result.get("pdf_base64"):
        result["status"] = "export_failed"
    return result


def execute_cover_letter_chain(resume_text: str, job_description: str, *, owner: str):
    return generate_letter(CoverLetterRequest(resume_text=resume_text, job_description=job_description), owner)
