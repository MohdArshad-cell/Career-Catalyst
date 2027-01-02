"""Gemini sees the job only. All evidence, scoring and suggested edits stay local."""
import html
import re
import time
from typing import Literal

from pydantic import BaseModel, Field
from fastapi import HTTPException

from .ats_xray_service import quality
from .tailor.text_profile import EMAIL
from .review_evidence import read_resume
from .tailor.job_context import TECH, compact_job, job_brief
from .shared import load_prompt
from .tailor import telemetry
from . import ai_gateway
from .tailor.validation import TOOLS, normalize_aliases, supported_skill


class Requirement(BaseModel):
    line: int = Field(strict=True)
    terms: list[str] = Field(max_length=80)
    priority: Literal["required", "preferred", "unclear"]
    basis: Literal["knowledge", "work", "credential", "duration"]


class Requirements(BaseModel):
    requirements: list[Requirement] = Field(max_length=80)


PREFERRED = re.compile(r"\b(?:preferred|optional|bonus|nice[- ]to[- ]have|a plus|desirable)\b", re.I)
REQUIRED = re.compile(r"\b(?:must|requires?|required|requirements?|essential|mandatory|minimum|need to)\b", re.I)
DURATION = re.compile(r"(?<![\d.])(\d{1,2}(?:\.\d+)?)\+?(?:\s*(?:[-–—]|to)\s*\d{1,2})?\+?\s*(years?|yrs?|months?)\b", re.I)
GENERAL_TENURE = re.compile(
    r"^\s*(?:of\s+)?(?:(?:overall|professional|total|work|industry|relevant|prior)\s+)*"
    r"(?:experience\s*)?(?:required|preferred|minimum)?\s*(?:[.,;]|$)", re.I)
VERSION_OPTIONS = re.compile(
    r"\b([a-z][\w.+#-]*)\s+(\d+(?:\.\d+)*(?:\s*(?:/|\bor\b)\s*(?:\1\s+)?\d+(?:\.\d+)*)+)\b", re.I)
WORK = re.compile(r"\b(?:hands[- ]on|production|develop\w*|built|building|implement\w*|deployed|using|"
                  r"experience (?:with|in|using)|manage\w*|deliver\w*|troubleshoot\w*|maintain\w*)\b", re.I)
EXEMPT = re.compile(r"\b(?:not (?:required|necessary)|no (?:prior )?experience (?:needed|necessary|required))\b", re.I)
CREDENTIAL = re.compile(r"\b(?:degree|bachelor|master|ph\.?d|certification|certified|licen[cs]e)\b", re.I)
GENERIC = {"experience", "skills", "team", "work", "years", "required", "preferred", "degree",
           "candidate", "qualifications", "responsibilities", "knowledge", "ability", "communication skills"}
WEIGHTS = {"required": 3, "preferred": 1, "unclear": 0}
EQUIVALENTS = {"relational database": ("mysql", "postgresql", "sqlite", "mariadb", "sql server")}
RELATED = {"spring framework": ("spring boot", "spring mvc"), "spring boot": ("spring framework",),
           "sql": ("postgresql", "mysql", "sqlite", "sql server")}


def canonical(value):
    # Resolve dotted framework names before the shared "JS" alias expands.
    text = re.sub(r"\b(react|vue)\.?js\b", r"\1", value.casefold())
    text = normalize_aliases(text).casefold()
    text = re.sub(r"\b(?:unit testing|unit tests?)\b", "unit test", text)
    text = re.sub(r"\b(?:troubleshoot(?:ing)?|troubleshot)\b", "troubleshoot", text)
    text = re.sub(r"\b(?:analy[sz]ed data|data analysis)\b", "data analysis", text)
    text = re.sub(r"\b(?:resolved (?:customer )?tickets|ticket resolution)\b", "ticket resolution", text)
    text = re.sub(r"\b(?:create[d]?|develop(?:ed|ing)?|build(?:ing)?|built|implement(?:ed|ing)?)\s+(?=(?:rest |web )?api\b)", "build ", text)
    text = re.sub(r"\b(?:customer service|customer support)\b", "customer support", text)
    text = re.sub(r"\b(?:powerbi|power bi)\b", "power bi", text)
    text = re.sub(r"\b(?:continuous delivery|continuous deployment)\b", "cd", text)
    text = re.sub(r"\bci\s*(?:/|and)\s*cd\b", "ci/cd", text)
    text = re.sub(r"\brest (?:web services?|api development)\b", "rest api", text)
    text = re.sub(r"\brelational databases\b", "relational database", text)
    text = re.sub(r"\b(?:bachelor(?:['’]?s)?(?: degree)?|b\.?sc|b\.?tech|b\.?s)\b", "bachelor", text)
    text = re.sub(r"\b(?:master(?:['’]?s)?(?: degree)?|m\.?sc|m\.?tech)\b", "master", text)
    text = re.sub(r"\b(report|dashboard|ticket|stakeholder|dataset|web service)s\b", r"\1", text)
    return " ".join(text.split())


def posting(text, evidence):
    """Use the Tailor parser, but send only redacted hiring criteria to the provider."""
    if len(text) > 40000:
        raise HTTPException(413, "Keep the job description within 40,000 characters.")
    brief = compact_job(job_brief(evidence.redact(html.unescape(text))))
    vacancy = {k: v for k, v in brief.items() if isinstance(v, str) and "[private]" not in v}
    lines, sections, seen = [], [], set()
    for section in ("required", "duties", "preferred", "technologies", "attributes", "context"):
        for line in brief.get(section, []):
            key = line.casefold()
            if key not in seen and re.search(r"\w", line.replace("[private]", "")):
                lines.append(line)
                sections.append(section)
                seen.add(key)
    experience = vacancy.get("experience")
    if experience and not any(experience.casefold() in s for s in seen):
        lines.append(experience)
        sections.append("required")
    return vacancy, lines, sections


def priority_for(section, line, proposed):
    if EXEMPT.search(line):
        return "unclear"
    if PREFERRED.search(line):
        return proposed if REQUIRED.search(line) else "preferred"
    if REQUIRED.search(line):
        return "required"
    if section == "preferred":
        return "preferred"
    return "required" if section in {"required", "duties"} else proposed


def explicit_groups(line):
    """Handle entire, unambiguous lists locally so omitted terms and ORs survive extraction."""
    value = line.strip().rstrip(".")
    if re.search(r",\s*(?:or\s+|[^,]+\s+or\s+)", value, re.I):
        choices = [t.strip() for t in re.split(r",\s*(?:or\s+)?|\s+or\s+", value, flags=re.I)]
        if all(TECH.fullmatch(t) or TOOLS.fullmatch(t) for t in choices):
            return [choices]
        return []
    if versions := VERSION_OPTIONS.fullmatch(value):
        return [[versions[1] + " " + n for n in re.findall(r"\d+(?:\.\d+)*", versions[2])]]
    groups = []
    value = re.sub(r",\s+and\s+", ", ", value, flags=re.I)
    for part in re.split(r"[,;]|\s+(?:and|&)\s+", value, flags=re.I):
        choices = [t.strip() for t in re.split(r"\s+or\s+", part, flags=re.I)]
        if not all(TECH.fullmatch(t) or TOOLS.fullmatch(t) for t in choices):
            return []
        groups.append(choices)
    return groups


def cited_terms(line, labels):
    """An unrelated slash or 'or' elsewhere on the line cannot join independent criteria."""
    if any(not t or len(t) > 80 or t.casefold() in GENERIC or "[private]" in t for t in labels):
        return None
    for match in VERSION_OPTIONS.finditer(line):
        versions = re.findall(r"\d+(?:\.\d+)*", match[2])
        options = [match[1] + " " + v for v in versions]
        tokens = {t.casefold() for t in [match[0], match[1], *options, *versions]}
        if all(t.casefold() in tokens for t in labels):
            return options
    if not all(supported_skill(t, line) for t in labels):
        return None
    if len(labels) > 1:
        spans = sorted((line.lower().find(t.lower()), len(t)) for t in labels)
        separators = [line[a+n:b].strip().lower() for (a, n), (b, _) in zip(spans, spans[1:])]
        if not all(s in {"or", "/", ",", ", or"} for s in separators) or set(separators) == {","}:
            return None
    return labels


def verified_candidates(lines, candidates, sections=None):
    sections = sections or ["context"] * len(lines)
    verified, covered = {}, set()
    invalid = 0

    def add(index, labels, priority, basis):
        line, section = lines[index], sections[index]
        priority = priority_for(section, line, priority)
        if any(DURATION.search(t) for t in labels) or (
                DURATION.search(line) and any(re.search(
                    DURATION.pattern + r"(?:\s+of)?(?:\s+\w+){0,2}\s+(?:with|using|in|of)\s+" +
                    re.escape(t) + r"(?![\w+#])", line, re.I) for t in labels)):
            basis = "duration"
        elif any(CREDENTIAL.search(t) for t in labels):
            basis = "credential"
        elif basis == "knowledge" and (section == "duties" or WORK.search(line)):
            basis = "work"
        key = tuple(sorted(set(map(canonical, labels))))
        row = dict(label=" or ".join(labels), terms=labels, priority=priority, basis=basis,
                   jd_quote=line, weight=WEIGHTS[priority], section=section)
        prior = verified.get(key)
        if not prior or (row["weight"], basis != "knowledge") > (prior["weight"], prior["basis"] != "knowledge"):
            verified[key] = row
        covered.add(index)

    # Simple lists are exact source data. The model handles more complex language.
    direct = set()
    for index, (line, section) in enumerate(zip(lines, sections)):
        priority = priority_for(section, line, "unclear")
        if priority != "unclear" and (groups := explicit_groups(line)):
            direct.add(index)
            for group in groups:
                add(index, group, priority, "knowledge")
    for item in candidates:
        if item.line in direct:
            continue
        labels = list(dict.fromkeys(t.strip() for t in item.terms))
        if labels and all(t.casefold() in GENERIC for t in labels):
            continue
        if not 0 <= item.line < len(lines) or not labels:
            invalid += 1
            continue
        line = lines[item.line]
        terms = cited_terms(line, labels)
        if not terms:
            if not EXEMPT.search(line):
                invalid += 1
            continue
        add(item.line, terms, item.priority, item.basis)
    for i, (line, section) in enumerate(zip(lines, sections)):
        if i in covered:
            continue
        priority = priority_for(section, line, "unclear")
        if priority == "unclear":
            continue
        if amount := DURATION.search(line):
            add(i, [amount[0]], priority, "duration")
        elif not re.search(r"\bor\b|/|\b(?:without|never|no|not)\b", line, re.I) and not CREDENTIAL.search(line):
            # Conservative local preview when the provider missed an entire line.
            for match in TECH.finditer(line):
                add(i, [match[0]], priority, "knowledge")
    if invalid:
        telemetry.count("invalid_jd_reference", invalid)
    grouped = {(term, row["jd_quote"]) for key, row in verified.items() if len(key) > 1 for term in key}
    return [row for key, row in verified.items()
            if len(key) != 1 or (key[0], row["jd_quote"]) not in grouped], invalid, covered


INTENT = re.compile(r"\b(?:want to|plan to|hoping to|interested in|looking to|aspiring|no experience|never used)\b", re.I)
LIST_ONLY = re.compile(r"^(?:skills|tools|stack|technologies|languages|frameworks)\s*:", re.I)
PRODUCTION = re.compile(r"\bproduction\b", re.I)


def has_term(name, text):
    if not supported_skill(name, text):
        return False
    # A release number is part of the tool name. Java 1 must not match Java 1.8.
    if re.search(r"\d$", name):
        return bool(re.search(r"(?<![\w+#])" + re.escape(name) + r"(?![\w+#]|\.\d)", text))
    return True


def assess(item, evidence, rows):
    basis, quote = item["basis"], item["jd_quote"]
    amount = DURATION.search(quote)
    if not item["weight"]:
        return "unclear", None, "The posting does not establish a firm requirement. Excluded from scoring."
    if basis == "duration":
        if not amount:
            return "unclear", None, "The requested duration is unclear."
        minimum = float(amount[1]) * (1 if amount[2].lower().startswith("month") else 12)
        if not minimum or re.search(r"\b(?:up to|maximum|at most|less than)\b", quote, re.I):
            return "unclear", None, "No positive minimum to score. Check the advertised experience range."
        if DURATION.search(item["label"]):
            if not GENERAL_TENURE.match(quote[amount.end():]) or re.search(
                    r"\b(?:with|using|for|of|in)\s*$", quote[:amount.start()], re.I):
                return "unclear", None, "Overall employment dates cannot establish time spent on this specific work."
            if not evidence.months:
                return "unclear", None, "Include month and year for each role to compare employment length."
            result = "matched" if evidence.months >= minimum else "partial"
            return result, None, f"{evidence.months} documented months against a {minimum:g}-month minimum. Overlap counts once."

    best = None
    production = PRODUCTION.search(quote)
    for term in item["terms"]:
        name = canonical(term)
        base = re.sub(r"\s+v?\d+(?:\.\d+)*$", "", name)
        for row, text in rows:
            if INTENT.search(text):
                continue
            direct = any(has_term(t, text) for t in (name, *EQUIVALENTS.get(name, ())))
            if not direct:
                degree = name.split(" ", 1)[0]
                if (basis == "credential" and degree in {"bachelor", "master"} and row["section"] == "education"
                        and has_term(degree, text)):
                    best = (1, row, "The degree level appears, but the exact qualification or field is not confirmed.")
                if not best and basis not in {"credential", "duration"}:
                    if base != name and has_term(base, text):
                        best = (0, row, "The tool appears, but the requested version is not confirmed.")
                    elif any(has_term(t, text) for t in RELATED.get(name, ())):
                        best = (0, row, "Related technology found. This does not establish direct experience with the requested tool.")
                continue
            credential = row["section"] in {"certifications", "education"}
            work = (row["kind"] == "bullet" and row["section"] in {"projects", "experience", "custom", "achievements"}
                    and len(text.split()) >= 3 and not LIST_ONLY.match(text)
                    and not re.fullmatch(r"[\w.+#/-]+(?:\s*[,|]\s*[\w.+#/-]+)+[.]?", text))
            if basis == "credential" and not credential:
                continue
            if basis == "duration":
                reason = "The skill appears, but its duration cannot be established from total employment."
            elif production and (not work or not supported_skill("production", text)
                                 or re.search(r"\b(?:non[- ]production|production[- ]like|simulated production)\b", text)):
                reason = "This entry does not establish production use."
            elif basis == "work" and not work:
                reason = "The term appears, but no work or project bullet shows how you used it."
            else:
                detail = ("Listed in education or certifications." if basis == "credential" else
                          "Shown in a work or project example." if work else
                          "Listed in the resume. The posting asks for knowledge.")
                return "matched", row, (f"{term} · " if len(item["terms"]) > 1 else "") + detail
            rank = 2 if work else 1
            if not best or rank > best[0]:
                best = rank, row, reason
    if best:
        return "partial", best[1], best[2]
    return "missing", None, "No supporting entry found in the extracted resume."


def next_step(item):
    label = item["label"]
    if item["basis"] == "duration":
        return "Show the dates of relevant roles using month and year. Count overlapping periods once."
    if item["basis"] == "credential":
        return f"If you hold {label}, include its full title and issuer under Education or Certifications."
    if item["status"] == "partial":
        if "version" in item["reason"]:
            return f"Check the version you used. Include {label} beside the project only if that version is accurate."
        if "production" in item["reason"]:
            return "Specify the environment where you used this. Keep benchmarks and coursework distinct from live deployments."
        return f"If you used {label}, describe the task, your contribution and the outcome in a work or project bullet."
    if item["basis"] == "work":
        return f"Look for a real example of {label} in your work or projects. Explain what you did and who benefited."
    return f"Include {label} only if you can demonstrate it. Otherwise treat this as a learning gap."


def build_report(evidence, lines, candidates, sections=None, vacancy=None, *, preview=False):
    health = quality(evidence)
    normalized = [(r, canonical(r["text"])) for r in evidence.rows]
    normalized.sort(key=lambda pair: pair[0]["kind"] != "bullet")
    sections = sections or ["context"] * len(lines)
    items, invalid, covered = verified_candidates(lines, candidates, sections)
    earned = possible = 0
    for item in items:
        status, row, reason = assess(item, evidence, normalized)
        if status == "unclear":
            item["weight"] = 0
        points = item["weight"] * {"matched": 1, "partial": .5}.get(status, 0)
        item.update(status=status, evidence=row, reason=reason, points=points)
        if status in {"partial", "missing"}:
            item["advice"] = next_step(item)
        earned += points
        possible += item["weight"]
        telemetry.count("requirement_" + status)
    # Do not charge for an incomplete extraction or an offline preview.
    unreviewed = [line for i, line in enumerate(lines) if i not in covered
                  and sections[i] in {"required", "preferred", "duties"} and not EXEMPT.search(line)]
    score = round(100 * earned / possible) if possible and not (invalid or preview or unreviewed) else None
    note = ""
    if unreviewed or invalid:
        note = "Some criteria could not be verified. Review the available evidence below or paste one requirement per line."
    elif preview and possible:
        note = "We found some explicit requirements locally, but the full posting could not be verified."
    elif not possible:
        note = "Include specific qualifications or duties from the job posting to get a match score."
    breakdown = {}
    for priority in ("required", "preferred"):
        group = [r for r in items if r["priority"] == priority and r["weight"]]
        breakdown[priority] = dict(total=len(group), earned=sum(r["points"] for r in group),
                                   possible=sum(r["weight"] for r in group),
                                   matched=sum(r["status"] == "matched" for r in group),
                                   partial=sum(r["status"] == "partial" for r in group),
                                   missing=sum(r["status"] == "missing" for r in group))
    if score is None:
        telemetry.count("unscored")
    gaps = sorted((r for r in items if r["status"] in {"missing", "partial"}), key=lambda r: (r["points"] - r["weight"], r["label"].casefold()))
    missing = [r["label"] for r in gaps if r["status"] == "missing"]
    # Lead with a fix grounded in an existing entry when several must-haves need work.
    partial = next((r for r in gaps if r["status"] == "partial" and r["priority"] == "required"), None)
    if partial:
        gaps.remove(partial)
        gaps.insert(0, partial)
    questions = [dict(question=f"What is a specific example of your work with {r['label']}?",
                      reasoning=r["reason"]) for r in gaps[:3]]
    actions = [dict(title=r["label"], jd=r["jd_quote"], source=r["evidence"], priority=r["priority"],
                    advice=r["advice"]) for r in gaps]
    for fix in health["suggestions"]:
        match = next((r for r in items if r["evidence"] and
                      r["evidence"]["id"] == fix["source_id"]), None)
        action = dict(title=fix["context"], advice=fix["critique"], rewrite=fix["rewrite_suggestion"],
                      source={"text": fix["weak_point"]}, jd=match["jd_quote"] if match else "")
        actions.append(action)
    durations = list(dict.fromkeys(m[0] for line in lines for m in DURATION.finditer(line)))
    ratio = health["impact_percentage"]
    # These are observations about the text the parser could read, never score multipliers.
    email = evidence.contact.get("email") or ""
    checks = [
        dict(label="Email", found=bool(EMAIL.fullmatch(email)),
             detail="Contact email recognized." if EMAIL.fullmatch(email) else "Check that your email is selectable text in the header."),
        dict(label="Experience or projects", found=bool(evidence.sections & {"experience", "projects"}),
             detail=f"{health['counts']['bullets']} bullets detected. Use clear headings for work and projects."),
        dict(label="Skills", found="skills" in evidence.sections,
             detail="Skills heading recognized." if "skills" in evidence.sections else "Skills may be in other sections. Use a Skills heading for a dedicated list."),
        dict(label="Education", found="education" in evidence.sections,
             detail="Education heading recognized." if "education" in evidence.sections else "Check the Education heading if a degree is requested."),
    ]
    return dict(score=score, rubric="Job match v2", earned=earned, possible=possible, requirements=items,
                vacancy=vacancy or {}, parsing_checks=checks, breakdown=breakdown, unreviewed=unreviewed, note=note,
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
    evidence = telemetry.timed("evidence", read_resume, resume_text)
    vacancy, lines, sections = telemetry.timed("job_extraction", posting, job_description, evidence)
    if not lines:
        return dict(build_report(evidence, lines, [], sections, vacancy), status="unscored")
    numbered = [[i, sections[i], line] for i, line in enumerate(lines)]
    # Never send the candidate's resume to the extraction model.
    try:
        extracted = ai_gateway.generate(service="ats_scanner", payload={"job_lines": numbered}, owner_id=owner,
                                        instructions=load_prompt("evaluate", "prompt_evaluate.txt"),
                                        response_schema=Requirements).data
    except HTTPException as error:
        if error.status_code not in {429, 502, 503, 504}:
            raise
        delay = (error.headers or {}).get("Retry-After")
        report = build_report(evidence, lines, [], sections, vacancy, preview=True)
        telemetry.count("local_review")
        return dict(report, status="local", note=error.detail if isinstance(error, ai_gateway.GatewayError)
                    else "Job requirements could not be verified.", retry_at=int(time.time()) + int(delay)
                    if delay and str(delay).isdigit() else None)
    report = telemetry.timed("scoring", build_report, evidence, lines, extracted.requirements,
                             sections, vacancy, preview=not extracted.requirements)
    return dict(report, status="verified" if report["score"] is not None else "unscored")
