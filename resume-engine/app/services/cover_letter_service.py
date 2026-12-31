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
from .tailor.validation import (CREDENTIAL, NEGATION, UNSAFE, claim_reason, concepts, facts, metric_reason,
                                metrics, normalize_aliases, supported_skill, technical_names)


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
        action = line[0].lower() + line[1:]
        task, method, tool = action.partition(" using ")
        if method and "," not in tool and len(tool.split()) <= 6:
            return f"Using {tool}, I {task}."
        return "I " + action + "."
    if row["kind"] == "bullet" and re.match(r"^(Build|Develop|Maintain|Manage|Review|Support|Prepare|Test|Design|Coordinate|Analyze)\b", line):
        return "I " + line[0].lower() + line[1:] + "."
    if row["kind"] == "bullet" and re.match(r"^[A-Za-z]+ing\s", line):
        return "My work included " + line[0].lower() + line[1:] + "."
    return ""


def letter_claims(text):
    """Compare the underlying example without treating narrative transitions as evidence."""
    text = normalize_aliases(text.strip())
    text = re.sub(r"^(?:also|additionally|in addition|for example|for instance|in particular|moreover|"
                  r"on that project|in this work|as part of that work),?\s+", "", text, flags=re.I)
    text = re.sub(r"\bI (?:also |have |previously )?", "", text)
    text = re.sub(r"\bby me\b", "", text, flags=re.I)
    text = re.sub(r"\bto (?:support|enable|facilitate) ", "for ", text, flags=re.I)
    text = re.sub(r"^for ([^,]+), (.+?)\.?$", r"\2 for \1", text, flags=re.I)
    return facts(text)


def letter_terms(text):
    # Apply these equivalents after voice normalization, and only equate
    # writing and creating when the object is a written artifact.
    terms = concepts(text)
    forms = {"test": "tested", "corrected": "resolved", "fixed": "resolved",
             "defect": "bug", "defects": "bug", "bugs": "bug"}
    if {"query", "queries", "report", "reports", "script", "scripts", "documentation"}.intersection(terms):
        forms["built"] = "wrote"
    return [forms.get(word, word) for word in terms]


def work_objects(claim):
    """Identify the work separately from the tool or purpose, regardless of word order."""
    core = re.split(r"\s+(?:using|via|with|in|for|at|on|to|by)\s+", claim.text,
                    maxsplit=1, flags=re.I)[0]
    return set(letter_terms(core)[1:])


def rejection(text, source, section=""):
    if UNSAFE.search(text) or re.search(r"[.!?]\s+", text):
        return "format"
    if section in {"projects", "education"}:
        text = re.sub(r"^(?:for|in|on|as part of) (?:my|a|this|the) project,\s+", "", text, flags=re.I)
    reason = claim_reason(source, text) or metric_reason(source, text, summary=True)
    if reason:
        return reason
    originals = letter_claims(source)
    proposed = letter_claims(text)
    if not proposed:
        return "incomplete"
    for claim in proposed:
        words = set(letter_terms(claim.text))
        if len(words) < 2:
            return "incomplete"
        for old in originals:
            if old.scope != claim.scope or not claim.versions <= old.versions:
                continue
            if not words.issubset(letter_terms(old.text)) or metric_reason(old.text, claim.text, summary=True):
                continue
            objects = work_objects(old)
            if objects and not objects.intersection(work_objects(claim)):
                continue
            break
        else:
            return "unsupported_detail"
    return None


def supported_sentence(text, source):
    return not rejection(text, source)


def framing(text, job):
    """Interest and future contribution can use job language, never candidate history."""
    text = text.strip()
    if not text or UNSAFE.search(text) or re.search(r"[.!?]\s+", text) or metrics(text):
        return False
    if re.search(r"\b(?:I (?:have|had|was|previously|used|led|built|wrote|\w+ed)|I['’]ve|"
                 r"I(?: am|['’]m) (?:an?|experienced|proficient|skilled)|"
                 r"my (?:experience|expertise|background|successful|proven|work|skills)|"
                 r"with (?:an? )?(?:experience|background)|as an? [^,]+, I|"
                 r"certified|licensed|managed|owned|achieved|earned|years?|clients?|"
                 r"previously|expertise|track record|after working|having worked)\b", text, re.I):
        return False
    if re.search(r"\bI (?:build|develop|manage|lead|use|maintain|design|test|run|work|specialize|own)\b", text, re.I):
        return False
    # Verify named entities in the posting. Future intent is not past work.
    names = {w.strip(".,:;") for w in text.split()[1:] if w.istitle() and w != "I"}
    names.update(technical_names(text))
    names.update(CREDENTIAL.findall(text))
    return all(supported_skill(name, job) for name in names)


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
    """Keep grounded examples first. Fill an evidence gap only when one remains."""
    sources = {r["id"]: r for r in rows}
    groups, links, used, missing = {1: [], 2: []}, {}, {}, {}
    seen = set()
    proposals = draft.sentences if draft else []
    rejected = draft._malformed if draft else 0
    telemetry.count("proposed_sentences", len(proposals) + rejected)
    telemetry.count("letter_reject_malformed", rejected)
    retained = recovered = 0
    for item in proposals:
        group, text = item.paragraph, item.text.strip()
        row = sources.get(item.source)
        if item.source == "job":
            if framing(text, job) and text not in links.values() and group not in links:
                links[group] = text
                telemetry.count("accepted_sentences")
                continue
            reason = "framing"
        elif not row:
            telemetry.count("invalid_source_ids")
            reason = "source"
        else:
            reason = rejection(text, row["text"], row["section"])
        if reason:
            rejected += 1
            telemetry.count("letter_reject_" + reason)
            if not row or item.source in used:
                continue
            # An independent trailing claim can be removed without rewriting the evidence.
            lead = re.split(r";\s+|,\s+(?=which\b|and\b|\w+ing\b)", text, maxsplit=1)[0]
            if lead == text or not supported_sentence(lead + ".", row["text"]):
                missing.setdefault(group, row)
                continue
            text = lead + "."
        key = frozenset(letter_terms(text))
        if key in seen:
            if not reason:
                rejected += 1
                telemetry.count("letter_reject_duplicate")
            continue
        if reason:
            recovered += 1
        else:
            telemetry.count("accepted_sentences")
        groups[group].append(text)
        used[item.source] = row
        seen.add(key)
        retained += 1

    # A substantial example tied to the job can stand on its own.
    standalone = any(links.get(group) and any(metrics(line) or len(line.split()) >= 12 for line in lines)
                     for group, lines in groups.items())
    for group, sentences in groups.items():
        if sentences or standalone or len(used) >= 2:
            continue
        row = missing.get(group)
        if not row or row["id"] in used:
            row = next((r for r in rows if r["id"] not in used and (r["relevant"] or not retained)), None)
        if not row or not (line := local_sentence(row)) or not supported_sentence(line, row["text"]):
            continue
        key = frozenset(letter_terms(line))
        if key not in seen:
            sentences.append(line)
            seen.add(key)
            used[row["id"]] = row
            recovered += 1

    for group, link in links.items():
        if retained and groups[group]:
            groups[group].append(link)
            retained += 1
    telemetry.count("rejected_letter_sentences", rejected)
    telemetry.count("source_recoveries", recovered)
    telemetry.count("retained_ai_sentences", retained)
    body = [" ".join(items) for items in groups.values() if items]
    if not body:
        raise HTTPException(422, "Add a concrete project, internship, coursework or work example to your resume.")
    supported = any(row["relevant"] for row in used.values()) and (standalone or len(used) >= 2)
    return body, list(used.values()), retained, bool(rejected or recovered), supported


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

    body, used, retained, changed, supported = telemetry.timed("validation", recover, draft, rows, job)
    weights = job_weights(job)
    if retained:
        if (framing(draft.opening, job + "\n" + target) and relevance(draft.opening, weights)
                and (not request.company or request.company.casefold() in draft.opening.casefold())):
            opening = draft.opening.strip()
        else:
            changed = True
        if framing(draft.closing, job) and len(draft.closing.split()) >= 4 and re.search(
                r"\b(?:thank\w*|discuss\w*|conversation|speak\w*|talk\w*|interview|connect\w*|hear\w*|meet\w*)\b",
                draft.closing, re.I):
            closing = draft.closing.strip()
        else:
            changed = True

    salutation = "Dear " + (request.recipient or "Hiring Manager") + ","
    text = "\n\n".join([salutation, opening, *body, closing, "Sincerely,", header["name"]])
    files = telemetry.timed("pdf_render", export, header, text)
    exported = bool(files.get("pdf_base64") and files.get("docx_base64"))
    # Assess what the reader gets, independently of rejection and recovery counters.
    ready = bool(supported and relevance(opening, weights) and closing)
    complete = exported and ready
    if sample:
        mode = "sample"
    elif not retained:
        mode = "local"
        reason = (reason or "No AI examples could be verified.") + " This local draft uses your resume. Review it before sending."
    elif not ready:
        mode = "needs_review"
        reason = "Review the draft before sending. Connect a specific example from your resume to the role."
    elif changed:
        mode = "assisted"
        reason = "AI drafted your letter. We restored or removed wording after checking it against your resume."
    else:
        mode = "verified"
        reason = "Written by AI and checked against your resume."

    # Preserve the existing free-result contract, including complete assisted letters.
    status = "partial" if mode in {"assisted", "needs_review"} or (request.editor and mode == "local") else mode
    if not exported:
        status = "export_failed"
    telemetry.label("letter_mode", mode)
    telemetry.label("document_complete", complete)
    telemetry.count("final_word_count", len(text.split()))
    return dict(status=status, mode=mode, complete=complete, header=header, text=text,
                note=reason, retry_at=retry, focus=role, **files,
                evidence=[dict(id=r["id"], context=r["context"], text=r["text"]) for r in used])


def execute_cover_letter_chain(resume_text: str, job_description: str, *, owner: str):
    return generate_letter(CoverLetterRequest(resume_text=resume_text, job_description=job_description), owner)
