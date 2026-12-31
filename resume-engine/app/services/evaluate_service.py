"""Gemini sees the job only. All evidence, scoring and suggested edits stay local."""
import re
import time
from typing import Literal

from pydantic import BaseModel, Field
from fastapi import HTTPException

from .ats_xray_service import quality
from .review_evidence import job_lines, read_resume
from .shared import load_prompt
from .tailor import telemetry
from . import ai_gateway
from .tailor.validation import normalize_aliases, supported_skill


class Requirement(BaseModel):
    line: int = Field(strict=True)
    terms: list[str] = Field(max_length=80)
    priority: Literal["required", "preferred", "unclear"]
    basis: Literal["knowledge", "work", "credential", "duration"]


class Requirements(BaseModel):
    requirements: list[Requirement] = Field(max_length=80)


PREFERRED = re.compile(r"\b(?:preferred|optional|bonus|nice[- ]to[- ]have|a plus|desirable)\b", re.I)
REQUIRED = re.compile(r"\b(?:must|requires?|required|requirements?|essential|mandatory|minimum|need to)\b", re.I)
DURATION = re.compile(r"\b(\d{1,2})(?:\s*[-–]\s*\d{1,2})?\+?\s*(years?|yrs?|months?)\b", re.I)
GENERAL_TENURE = re.compile(
    r"^\s*(?:of\s+)?(?:(?:overall|professional|total|work|industry|relevant)\s+)*"
    r"(?:experience\s*)?(?:required|preferred|minimum)?\s*(?:[.,;]|$)", re.I)
VERSION_OPTIONS = re.compile(
    r"\b(?P<tool>[a-z][\w.+#-]*)\s+(?P<first>\d+(?:\.\d+)*)\s+(?:or|/)\s+"
    r"(?:(?P=tool)\s+)?(?P<second>\d+(?:\.\d+)*)\b", re.I)
WORK = re.compile(r"\b(?:hands[- ]on|production|develop\w*|built|building|implement\w*|deployed|using)\b", re.I)
GENERIC = {"experience", "skills", "team", "work", "years", "required", "preferred",
           "candidate", "qualifications", "responsibilities", "knowledge", "ability", "communication skills"}
EQUIVALENTS = {"relational database": ("mysql", "postgresql", "sqlite", "mariadb", "sql server"),
               "relational databases": ("mysql", "postgresql", "sqlite", "mariadb", "sql server")}


def canonical(value):
    text = normalize_aliases(value).casefold()
    text = re.sub(r"\b(?:react\.js|reactjs)\b", "react", text)
    text = re.sub(r"\brest api development\b", "rest api", text)
    return " ".join(text.split())


def verified_candidates(lines, candidates):
    """Require literal evidence in the cited JD line. Dedupe before assigning weight."""
    verified = {}
    categories = []
    heading = None
    invalid = 0
    for line in lines:
        if len(line.split()) <= 5 and (line.endswith(":") or line.lower() in
                                        {"requirements", "qualifications", "preferred qualifications", "responsibilities"}):
            heading = "preferred" if PREFERRED.search(line) else "required" if REQUIRED.search(line) else None
        categories.append(heading)
    for item in candidates:
        if not 0 <= item.line < len(lines) or not item.terms:
            telemetry.count("invalid_jd_reference")
            invalid += 1
            continue
        line = lines[item.line]
        labels = list(dict.fromkeys(term.strip() for term in item.terms))
        if all(term.casefold() in GENERIC for term in labels):
            continue
        if any(not term or term.casefold() in GENERIC or "[private]" in term or
               not supported_skill(term, line) for term in labels):
            telemetry.count("invalid_jd_reference")
            invalid += 1
            continue
        # A shorthand such as Java 11 or 17 must never match an unrelated 17.
        for group in VERSION_OPTIONS.finditer(line):
            options = [group["tool"] + " " + group[k] for k in ("first", "second")]
            tokens = {canonical(t) for t in [*options, group["second"], group["tool"], group[0]]}
            if all(canonical(t) in tokens for t in labels):
                labels = options
                break
        if len(labels) > 1 and not re.search(r"\bor\b|/", line, re.I):
            telemetry.count("invalid_alternative")
            invalid += 1
            continue
        priority = categories[item.line] or item.priority
        if PREFERRED.search(line) and REQUIRED.search(line):
            priority = item.priority
        if PREFERRED.search(line) and not REQUIRED.search(line):
            priority = "preferred"
        elif REQUIRED.search(line) and not PREFERRED.search(line):
            priority = "required"
        if re.search(r"\b(?:not required|no experience necessary)\b", line, re.I):
            priority = "unclear"
        basis = item.basis
        if DURATION.search(line) and (basis == "duration" or any(DURATION.search(t) for t in labels)
                                     or any(re.search(r"\b(?:with|using|of|in)\s+" + re.escape(t), line, re.I)
                                            for t in labels)):
            basis = "duration"
        elif basis == "knowledge" and WORK.search(line):
            basis = "work"
        key = tuple(sorted(set(map(canonical, labels))))
        order = {"required": 3, "preferred": 1, "unclear": 0}
        row = dict(label=" or ".join(labels), terms=labels, priority=priority,
                   basis=basis, jd_quote=line, weight=order[priority])
        if key not in verified or row["weight"] > verified[key]["weight"]:
            verified[key] = row
    # Collapse redundant single entries from the same alternative clause.
    grouped = {(term, row["jd_quote"]) for key, row in verified.items() if len(key) > 1 for term in key}
    return [row for key, row in verified.items()
            if len(key) != 1 or (key[0], row["jd_quote"]) not in grouped], invalid


def assess(item, evidence, rows):
    basis = item["basis"]
    amount = DURATION.search(item["jd_quote"])
    if not item["weight"]:
        return "unclear", None, "Confirm how important this requirement is before scoring it."
    if basis == "duration":
        if not amount:
            return "unclear", None, "The required duration is unclear."
        months = int(amount[1]) * (1 if amount[2].lower().startswith("month") else 12)
        if DURATION.search(item["label"]):
            if not GENERAL_TENURE.match(item["jd_quote"][amount.end():]) or re.search(
                    r"\b(?:with|using|for|of|in)\s*$", item["jd_quote"][:amount.start()], re.I):
                return "unclear", None, "Overall tenure cannot establish time spent on one skill."
            if not evidence.months:
                return "unclear", None, "Complete employment dates are needed to estimate tenure."
            result = "matched" if evidence.months >= months else "partial"
            return result, None, f"{evidence.months} documented work months after merging overlapping dates."
    best = None
    for term in item["terms"]:
        name = canonical(term)
        for row, normalized in rows:
            if not any(supported_skill(alt, normalized) for alt in (name, *EQUIVALENTS.get(name, ()))):
                continue
            work = (row["kind"] == "bullet" and row["section"] in {"projects", "experience", "custom"}
                    and len(normalized.split()) >= 3 and not re.match(
                        r"^(?:skills|tools|stack|technologies|languages)\s*:", normalized))
            credential = row["section"] in {"certifications", "education"}
            if basis == "credential" and not credential:
                continue
            rank = 2 if work or credential else 1
            if best is None or rank > best[0]:
                best = (rank, row)
            if basis == "duration":
                continue
            if basis == "work" and (not work or
                    ("production" in item["jd_quote"].lower() and "production" not in normalized)):
                continue
            return "matched", row, "Supported by this resume entry."
    if best:
        reason = ("A mention cannot establish how long you used this skill." if basis == "duration" else
                  "Mentioned, but the requested work is not demonstrated here.")
        return "partial", best[1], reason
    return "missing", None, "No matching evidence found in the extracted resume."


def build_report(evidence, lines, candidates):
    health = quality(evidence)
    normalized = [(r, canonical(r["text"])) for r in evidence.rows]
    normalized.sort(key=lambda pair: pair[0]["kind"] != "bullet")
    items, invalid = verified_candidates(lines, candidates)
    earned = possible = 0
    for item in items:
        status, row, reason = assess(item, evidence, normalized)
        if status == "unclear":
            item["weight"] = 0
        points = item["weight"] * {"matched": 1, "partial": .5}.get(status, 0)
        item.update(status=status, evidence=row, reason=reason, points=points)
        earned += points
        possible += item["weight"]
        telemetry.count("requirement_" + status)
    # Do not publish an inflated score when requirements failed source checks.
    score = round(100 * earned / possible) if possible and not invalid else None
    if invalid:
        health["red_flags"].append(
            "Some job requirements could not be verified against the posting. Only verified rows are shown. "
            "Try putting each requirement on its own line.")
    if score is None:
        telemetry.count("unscored")
    gaps = sorted((r for r in items if r["status"] in {"missing", "partial"}), key=lambda r: -r["weight"])
    missing = [r["label"] for r in gaps if r["status"] == "missing"]
    questions = [dict(question=f"What is a specific example of your work with {r['label']}?",
                      reasoning=r["reason"]) for r in gaps[:3]]
    actions = [dict(title=r["label"], jd=r["jd_quote"], source=r["evidence"],
                    advice=(f"Where have you used {r['label']}? Add the task under that role or project only if accurate."
                            if r["status"] == "missing" else
                            "If accurate, add the role, task and scope that demonstrate this requirement."))
               for r in gaps]
    for fix in health["suggestions"]:
        match = next((r for r in items if r["evidence"] and
                      r["evidence"]["id"] == fix["source_id"]), None)
        action = dict(title=fix["context"], advice=fix["critique"], rewrite=fix["rewrite_suggestion"],
                      source={"text": fix["weak_point"]}, jd=match["jd_quote"] if match else "")
        if action["rewrite"] and len(actions) >= 3 and not any(a.get("rewrite") for a in actions[:3]):
            actions.insert(2, action)
        else:
            actions.append(action)
    durations = list(dict.fromkeys(m[0] for line in lines for m in DURATION.finditer(line)))
    ratio = health["impact_percentage"]
    return dict(score=score, rubric="Job match v1", earned=earned, possible=possible, requirements=items,
                quality=health, actions=actions[:3], missing_keywords=missing,
                dimension_scores=dict(keyword_match=score, **health["dimensions"]),
                red_flags=[f"Required evidence missing · {x['label']}" for x in gaps
                           if x["weight"] == 3 and x["status"] == "missing"] + health["red_flags"],
                keyword_context_warnings=[f"{x['label']} · {x['reason']}" for x in gaps if x["status"] == "partial"],
                interview_danger_zones=questions,
                constructive_roasts=[dict(weak_bullet=f["weak_point"], critique=f["critique"],
                                          rewrite=f["rewrite_suggestion"]) for f in health["suggestions"]
                                      if f["rewrite_suggestion"]],
                seniority_alignment=dict(jd_required_yoe=", ".join(durations) or "Not specified",
                                         resume_yoe=f"{evidence.months} documented months" if evidence.months else "Unclear",
                                         alignment_feedback="Overlapping dates count once. Tool-specific tenure is assessed separately."),
                task_vs_impact=dict(tasks_percentage=100-ratio if ratio is not None else None,
                                    impact_percentage=ratio, feedback=health["executive_summary"]),
                jd_quality=dict(is_generic=not possible, missing_context=[] if possible else ["Specific job requirements"],
                                strategy_suggestion="Include the role's required skills and responsibilities."))


def execute_evaluate_chain(resume_text: str, job_description: str, *, owner: str):
    evidence = read_resume(resume_text)
    lines = job_lines(job_description, evidence)
    if not lines or not any(re.search(r"\w{2}", line) for line in lines):
        return build_report(evidence, lines, [])
    # Never send the candidate's resume to the extraction model.
    try:
        extracted = ai_gateway.generate(service="ats_scanner", payload={"job_lines": list(enumerate(lines))}, owner_id=owner,
                                        instructions=load_prompt("evaluate", "prompt_evaluate.txt"),
                                        response_schema=Requirements).data
    except HTTPException as error:
        if error.status_code not in {429, 502, 503, 504}:
            raise
        delay = (error.headers or {}).get("Retry-After")
        report = build_report(evidence, lines, [])
        telemetry.count("local_review")
        return dict(report, status="local", note=error.detail if isinstance(error, ai_gateway.GatewayError)
                    else "Job requirements could not be verified.", retry_at=int(time.time()) + int(delay)
                    if delay and str(delay).isdigit() else None)
    report = build_report(evidence, lines, extracted.requirements)
    return dict(report, status="verified" if report["score"] is not None else "unscored")
