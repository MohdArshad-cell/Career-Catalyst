"""Gemini sees the job only. All evidence, scoring and suggested edits stay local."""
import html
import json
import re
import time
from typing import Literal

from pydantic import BaseModel, Field, PrivateAttr, ValidationError
from pydantic_core import from_json
from fastapi import HTTPException

from .ats_xray_service import quality
from .tailor.text_profile import EMAIL
from .review_evidence import read_resume
from .tailor.job_context import TECH, compact_job, job_brief
from .scanner_score import overview, unique_criteria, weighted_score
from .scanner_criteria import EQUIVALENT, INTEREST, QUALIFICATION_LEAD, knowledge_request, local_groups
from .shared import load_prompt
from .tailor import telemetry
from . import ai_gateway
from .tailor.validation import TOOLS, supported_skill
from .scanner_match import DATABASES, EXAMPLES_FOR, VERBS, canonical, concepts, has_term, passages, wording_match


class Requirement(BaseModel):
    line: int = Field(strict=True)
    terms: list[str] = Field(max_length=80)
    priority: Literal["required", "preferred", "unclear"]
    basis: Literal["knowledge", "work", "credential", "duration"]


class Requirements(BaseModel):
    requirements: list[Requirement] = Field(max_length=80)
    _incomplete: bool = PrivateAttr(default=False)


def parse_requirements(text, truncated):
    """Use complete rows from JSON mode without trusting malformed siblings."""
    body = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.I)
    partial = truncated
    try:
        value = from_json(body)
    except ValueError:
        # Recover complete rows on either side of a damaged line. Every row
        # still passes the same type and verbatim source checks before use.
        value = []
        for line in body.splitlines():
            try:
                row = json.loads(line.strip().rstrip(","))
            except (ValueError, RecursionError):
                continue
            if (isinstance(row, dict) and "line" in row) or (isinstance(row, list) and len(row) == 4):
                value.append(row)
        if not value:
            value = from_json(body, allow_partial=True)
        partial = True
    rows = value.get("requirements") if isinstance(value, dict) else value
    if not isinstance(rows, list):
        raise ValueError("No requirement list")
    valid = []
    for row in rows[:80]:
        if isinstance(row, list) and len(row) == 4:
            row = dict(zip(("line", "terms", "priority", "basis"), row))
        try:
            valid.append(Requirement.model_validate(row))
        except ValidationError:
            partial = True
            telemetry.count("invalid_requirement_row")
    if partial or len(rows) > 80:
        telemetry.count("partial_extraction")
    extracted = Requirements(requirements=valid)
    extracted._incomplete = partial or len(rows) > 80
    return extracted


PREFERRED = re.compile(r"\b(?:preferred|optional|bonus|nice[- ]to[- ]have|a plus|desirable)\b", re.I)
REQUIRED = re.compile(r"\b(?:must|requires?|required|requirements?|essential|mandatory|minimum|need to)\b", re.I)
DURATION = re.compile(r"(?<![\d.])(\d{1,2}(?:\.\d+)?)\+?(?:\s*(?:[-–—]|to)\s*\d{1,2})?\+?\s*(years?|yrs?|months?)\b", re.I)
GENERAL_TENURE = re.compile(
    r"^\s*(?:of\s+)?(?:(?:overall|professional|total|work|industry|relevant|prior)\s+)*"
    r"(?:experience\s*)?(?:required|preferred|minimum)?\s*(?:[.,;]|$)", re.I)
VERSION_OPTIONS = re.compile(
    r"\b([a-z][\w.+#-]*)\s+(\d+(?:\.\d+)*(?:\s*(?:/|\bor\b)\s*(?:\1\s+)?\d+(?:\.\d+)*)+)\b", re.I)
WORK = re.compile(r"\b(?:hands[- ]on|production|develop\w*|built|building|implement\w*|deployed|using|"
                  r"experience (?:with|in|using)|manage\w*|deliver\w*|troubleshoot\w*|maintain(?:s|ing|ed)?)\b", re.I)
EXEMPT = re.compile(r"\b(?:not (?:required|necessary)|no (?:prior )?experience (?:needed|necessary|required))\b", re.I)
CREDENTIAL = re.compile(r"\b(?:degree|bachelor|master|ph\.?d|certification|certified|licen[cs]e)\b", re.I)
GENERIC = {"experience", "skills", "team", "work", "years", "required", "preferred", "degree",
           "candidate", "qualifications", "responsibilities", "knowledge", "ability", "communication skills"}
WEIGHTS = {"required": 3, "preferred": 1, "unclear": 0}


BOILERPLATE = re.compile(
    r"^(?:we (?:offer|provide|are an equal|are a leading)|our (?:benefits|perks|mission|company|values)|"
    r"equal opportunity|competitive (?:salary|compensation)|health insurance|paid time off|apply (?:now|here|by)|"
    r"submit your|to apply|send your|recruitment agency|all qualified applicants|applicants will receive|"
    r"privacy (?:notice|policy)|follow us|visit our|click here|learn more about us|about us)\b", re.I)


def posting(text, evidence):
    """Use the Tailor parser, but send only redacted hiring criteria to the provider."""
    if len(text) > 40000:
        raise HTTPException(413, "Keep the job description within 40,000 characters.")
    brief = compact_job(job_brief(evidence.redact(html.unescape(text))))
    vacancy = {k: v for k, v in brief.items() if isinstance(v, str) and "[private]" not in v}
    lines, sections, seen = [], [], set()
    for section in ("required", "duties", "preferred", "technologies", "attributes", "context"):
        for line in brief.get(section, []):
            if BOILERPLATE.match(line):
                continue
            if REQUIRED.search(line) and PREFERRED.search(line):
                clauses = re.split(r"\s*(?:;|,\s*(?:but\s+)?|\s+but\s+)\s*", line, flags=re.I)
                if all(bool(REQUIRED.search(c)) != bool(PREFERRED.search(c)) for c in clauses):
                    for clause in clauses:
                        if clause.casefold() not in seen:
                            lines.append(clause)
                            sections.append("preferred" if PREFERRED.search(clause) else "required")
                            seen.add(clause.casefold())
                    continue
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
    if section == "context" and QUALIFICATION_LEAD.match(line):
        return "required"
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


def verified_candidates(lines, candidates, sections=None, *, partial=False):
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
        elif knowledge_request(line, labels[0]):
            basis = "knowledge"
        elif basis == "knowledge" and (section == "duties" or WORK.search(line)):
            basis = "work"
        if INTEREST.search(line) or section == "attributes" and not REQUIRED.search(line):
            priority = "unclear"
        key = tuple(sorted(set(map(canonical, labels))))
        if basis == "duration" and DURATION.search(line):
            key = (*key, DURATION.search(line)[0].casefold())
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
        if CREDENTIAL.search(line) and EQUIVALENT.search(line):
            direct.add(index)
            add(index, [line.rstrip(".")], priority, "credential")
        elif priority != "unclear" and (groups := explicit_groups(line)):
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
        # A provider may split a slash-separated choice into two independent rows.
        # Keep the original choice even if one of the two rows was truncated.
        if terms and len(terms) == 1 and "/" in line:
            for options, _ in local_groups(line):
                if len(options) > 1 and (terms[0].casefold() in {t.casefold() for t in options}
                                         or terms[0].casefold() == "/".join(options).casefold()):
                    terms = options
                    break
        if not terms:
            if not EXEMPT.search(line):
                invalid += 1
            continue
        add(item.line, terms, item.priority, item.basis)
    recovered = 0
    for i, (line, section) in enumerate(zip(lines, sections)):
        if i in covered:
            # Truncation can occur halfway through a list on a single line.
            if (partial or ("," in line and QUALIFICATION_LEAD.match(line))) and i not in direct and not (
                    DURATION.search(line) or INTEREST.search(line)):
                cited = [canonical(term) for row in verified.values() if row["jd_quote"] == line
                         for term in row["terms"]]
                priority = priority_for(section, line, "unclear")
                if priority != "unclear":
                    for labels, basis in local_groups(line):
                        if not any(has_term(canonical(t), c) or has_term(c, canonical(t))
                                   for t in labels for c in cited):
                            add(i, labels, priority, basis)
                            recovered += 1
            continue
        priority = priority_for(section, line, "unclear")
        if priority == "unclear":
            continue
        if INTEREST.search(line):
            add(i, [line.rstrip(".")], "unclear", "knowledge")
            continue
        if amount := DURATION.search(line):
            add(i, [amount[0]], priority, "duration")
            continue
        groups = local_groups(line)
        if groups:
            recovered += 1
        for labels, basis in groups:
            add(i, labels, priority, basis)
    if recovered:
        telemetry.count("local_criteria_lines", recovered)
    if invalid:
        telemetry.count("invalid_jd_reference", invalid)
    grouped = {(term, row["jd_quote"]) for key, row in verified.items() if len(key) > 1 for term in key}
    return [row for key, row in verified.items()
            if len(key) != 1 or (key[0], row["jd_quote"]) not in grouped], invalid, covered, recovered


PRODUCTION = re.compile(r"\bproduction\b", re.I)
NON_LIVE = re.compile(r"\b(?:non[- ]production|production[- ]like|simulated production|production[- ]ready)\b", re.I)


def match_example(name, basis, need, passage):
    """Rank explicit matches over contextual evidence, then related examples."""
    row = passage.row
    credential = row["section"] in {"certifications", "education"}
    if basis == "credential" and not credential:
        return None
    base = re.sub(r"\s+v?\d+(?:\.\d+)*$", "", name)
    degree = name.split(" ", 1)[0]
    best = None
    for text, words in passage.parts:
        explanation = None
        if has_term(name, text):
            explanation = ("Listed in education or certifications." if basis == "credential" else
                           "Shown in a work or project example." if passage.work else
                           "Listed in the resume. The posting asks for knowledge.")
        elif name == "version control" and (basis == "knowledge" or (
                passage.work and words & {"commit", "committed", "merged", "branch", "reviewed", "managed", "maintained"})) and any(
                has_term(tool, text) for tool in EXAMPLES_FOR[name]):
            explanation = "The resume names a version control system."
        elif need in ({"database", "optimized"}, {"database", "optimized", "query"},
                      {"database", "optimized", "performance"}) and passage.work and "optimized" in words and (
                words & {"query", "indexes", "index", "indexing"}
                and any(has_term(db, text) for db in (*DATABASES, "sql", "mongodb"))):
            explanation = "The example describes optimizing database queries or indexes."
        elif name == "customer support" and passage.work and "resolved" in words and (
                "customer" in words and words & {"issue", "complaints", "complaint", "inquiries", "ticket"}):
            explanation = "This work example shows customer requests or complaints being resolved."
        elif name == "distributed systems" and passage.work and "microservices" in words and (
                words & {"kafka", "rabbitmq", "messaging", "asynchronous"}):
            explanation = "The example documents microservices alongside messaging or asynchronous processing."
        elif name == "software development" and passage.work and "built" in words and (
                words & {"api", "software", "microservice", "application", "backend", "frontend"}):
            explanation = "This example describes building software."
        elif name == "relational database" and any(has_term(db, text) for db in DATABASES):
            explanation = "The resume names a relational database."
        elif basis != "credential" or degree in {"bachelor", "master"}:
            explanation = wording_match(need, words, passage)
        if explanation:
            if basis == "duration":
                reason = "The skill appears, but total employment does not establish time spent using it."
            elif basis == "work" and not passage.work:
                reason = "Mentioned here. A work or project example would show how you used it."
            else:
                return 4, explanation, text
            best = 3, reason, text
        elif not best:
            if basis == "credential" and degree in {"bachelor", "master"} and has_term(degree, text):
                best = 2, "Degree level found. The specific field or qualification is not confirmed.", text
            elif basis not in {"credential", "duration"}:
                if base != name and has_term(base, text):
                    best = 2, "The tool appears, but the requested version is not confirmed.", text
                elif any(has_term(alt, text) for alt in EXAMPLES_FOR.get(name, ())):
                    best = 2, "Related evidence found. It does not establish the full requirement.", text
                elif (basis == "work" and not passage.work and need & VERBS
                      and need - VERBS and (need - VERBS) <= words
                      and not (need - VERBS) <= {"team", "data", "project", "system"}):
                    best = 2, "The topic is listed, but no work example establishes the requested task.", text
                elif passage.work:
                    objects = need - VERBS
                    if objects and objects <= words and need & VERBS and not objects <= {"team", "project", "data", "system"}:
                        best = 2, "The subject appears, but the requested action or responsibility is not explicit.", text
                    elif need & VERBS & words and objects and objects <= passage.stack:
                        best = 2, "The project lists the technology, but this bullet does not directly link it to the work.", text
                    elif "sql" in need and "query" in need and (need - {"sql"}) <= words and any(has_term(db, text) for db in DATABASES):
                        best = 2, "Query work is documented for a relational database. SQL is not explicit.", text
    return best


def assess(item, evidence, rows):
    basis, quote = item["basis"], item["jd_quote"]
    amount = DURATION.search(quote)
    if INTEREST.search(quote):
        return "unclear", None, "Interest and willingness are personal preferences. Confirm these yourself."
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
            if not evidence.months and "experience" not in evidence.sections and not evidence.uncertain:
                return "missing", None, "No work history was found to support the minimum duration. Projects do not establish employment."
            if not evidence.months:
                return "unclear", None, "Include month and year for each role to compare employment length."
            result = "matched" if evidence.months >= minimum else "partial"
            return result, None, f"{evidence.months} documented months against a {minimum:g}-month minimum. Overlap counts once."

    if basis == "credential" and EQUIVALENT.search(quote):
        degree = re.search(r"\b(bachelor|master|ph\.?d)\b", canonical(quote))
        for passage in rows:
            if passage.row["section"] != "education":
                continue
            for text, _ in passage.parts:
                if not degree or not has_term(degree[1], text):
                    continue
                fields = re.split(r"\s+(?:in|of)\s+", canonical(quote), maxsplit=1)
                if len(fields) == 2:
                    areas = re.split(r",|\bor\b", fields[1].split("related field")[0])
                    if not any(len(area.strip()) > 2 and has_term(area.strip(), text) for area in areas):
                        continue
                return "matched", passage.row, "The listed degree satisfies an education option."
        return "unclear", None, "Equivalent practical experience is accepted. Its equivalence needs a human review."
    best = None
    production = PRODUCTION.search(quote)
    for term in item["terms"]:
        name = canonical(term)
        need = concepts(name)
        for passage in rows:
            match = match_example(name, basis, need, passage)
            if not match:
                continue
            rank, reason, text = match
            if rank == 2 and basis == "knowledge" and name == "spring framework" and re.search(
                    r"\bor (?:other|related|similar) (?:java )?frameworks?\b", quote, re.I):
                rank, reason = 4, "The posting accepts related frameworks. A Spring framework is listed here."
            if rank == 4 and production and (not passage.work or not supported_skill("production", text)
                                             or NON_LIVE.search(text)):
                rank, reason = 3, "This entry does not establish production use."
            if rank == 4:
                return "matched", passage.row, (f"{term} · " if len(item["terms"]) > 1 else "") + reason
            if not best or rank > best[0]:
                best = rank, passage.row, reason
    if best:
        return "partial", best[1], best[2]
    if re.search(r"\b(?:collaborative environment|communicate clearly|work effectively)\b", quote, re.I):
        return "unclear", None, "A resume alone cannot establish working style. Consider a specific team example."
    prefix = quote.casefold().partition(item["terms"][0].casefold())[0]
    if re.search(r"\bor interest in\b|\bwillingness to\b", prefix, re.I):
        return "unclear", None, "The posting accepts interest in this area. A resume cannot reliably establish that."
    return "missing", None, "No supporting entry found in the extracted resume."


def next_step(item):
    label = item["label"]
    if item["basis"] == "duration":
        if item["status"] == "missing":
            return "List any relevant internships or employment with accurate dates. Keep independent projects in their own section."
        return "Show the dates of relevant roles using month and year. Count overlapping periods once."
    if item["basis"] == "credential":
        return "List the exact qualification, field of study and institution if applicable. Keep coursework separate from a completed degree."
    name = canonical(label)
    if name in {"docker", "kubernetes", "containerization"}:
        return f"If you used {label}, name the service you packaged or deployed and whether it ran locally, in testing or in production."
    if name in {"power bi", "tableau", "excel", "data visualization"}:
        return f"If applicable, name the report or dashboard you created with {label}, its audience and the decision it informed."
    if name in {"customer support", "customer service", "issue resolution", "support tickets"}:
        return "Describe a customer issue you resolved, how you investigated it and the outcome. Include volume only if you have records."
    if name in {"database optimization", "query optimization", "sql query optimization"}:
        return "If you tuned a query or index, name the database, the bottleneck and any measured change in latency."
    if name in {"lead a team", "leadership", "people management"}:
        return "Give a decision or responsibility you personally owned. Keep participation distinct from managing a team."
    if name in {"distributed systems", "microservices"}:
        return "If applicable, describe which services communicated, the protocol or queue used and how you handled failures."
    if name in {"api development", "rest api", "rest api development"}:
        return "Identify one endpoint you implemented, the workflow it supported and any verified change in performance or reliability."
    if name == "version control":
        return "If relevant, name the tool you used and describe a branch, merge or code review you contributed to."
    if name == "testing":
        return "If you wrote or ran tests, specify what you checked, the test type and any issue you caught."
    if name == "cross-functional teams":
        return "Name the groups you worked with, your part in a shared decision and what the team delivered."
    if item["status"] == "partial":
        source = item["evidence"]
        if source and source.get("technologies") and has_term(name, canonical(source["technologies"])):
            return f"The project lists {label}. If you used it for this task, specify which part depended on it."
        if "version" in item["reason"]:
            return f"Check the version you used. Include {label} beside the project only if that version is accurate."
        if "production" in item["reason"]:
            return "Specify the environment where you used this. Keep benchmarks and coursework distinct from live deployments."
        if "Related evidence" in item["reason"] or "subject appears" in item["reason"]:
            return "Clarify the specific technique or responsibility in the cited example. Keep related experience distinct from direct experience."
        return "Add the task you performed and what changed to the relevant project or work entry. Keep only details you can confirm."
    if item["basis"] == "work":
        return "If you have done this work, name the task, your contribution and the result in the most relevant role."
    if item["priority"] == "preferred":
        return f"Optional for this role. If you have used {label}, link it to a specific deliverable in the relevant role or project."
    return f"If you have used {label}, include a specific example in a project, course or job. Otherwise leave it out."


def build_report(evidence, lines, candidates, sections=None, vacancy=None, *, preview=False):
    health = quality(evidence)
    normalized = passages(evidence.rows)
    sections = sections or ["context"] * len(lines)
    items, invalid, covered, recovered = verified_candidates(lines, candidates, sections, partial=preview)
    preview = preview or bool(recovered)
    items = unique_criteria(items)
    for item in items:
        status, row, reason = assess(item, evidence, normalized)
        item.update(status=status, evidence=row, reason=reason)
        if status in {"partial", "missing"}:
            item["advice"] = next_step(item)
        telemetry.count("requirement_" + status)
    cards, value = weighted_score(items, evidence, health)
    possible = 100 if cards else 0
    earned = round(sum(c["earned"] for c in cards), 1)
    # Do not charge for an incomplete extraction or an offline preview.
    unreviewed = [line for i, line in enumerate(lines) if i not in covered
                  and priority_for(sections[i], line, "unclear") != "unclear"]
    score = value if not (invalid or preview or unreviewed) else None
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
        breakdown[priority] = dict(total=len(group), earned=round(sum(r["points"] for r in group), 2),
                                   possible=round(sum(r["weight"] for r in group), 2),
                                   matched=sum(r["status"] == "matched" for r in group),
                                   partial=sum(r["status"] == "partial" for r in group),
                                   missing=sum(r["status"] == "missing" for r in group))
    # An estimate is distinct from a verified score. Only the latter can trigger a debit.
    scorable = sum(bool(item["weight"]) for item in items)
    estimate = (value if score is None and possible and scorable >= 3
                and len({r["jd_quote"] for r in items if r["weight"]}) >= 2 and not unreviewed else None)
    if score is None:
        telemetry.count("unscored")
    gaps = sorted((r for r in items if r["status"] in {"missing", "partial"}), key=lambda r: (r["priority"] != "required", r["points"] - r["weight"], r["label"].casefold()))
    missing = [r["label"] for r in gaps if r["status"] == "missing"]
    # Lead with a fix grounded in an existing entry when several must-haves need work.
    partial = next((r for r in gaps if r["status"] == "partial" and r["priority"] == "required"), None)
    if partial:
        gaps.remove(partial)
        gaps.insert(0, partial)
    questions = []
    actions = []
    # Lead with different job lines at each priority before offering a second
    # suggestion from one line. Required gaps always precede preferences.
    seen = set()
    ranked = []
    for index, gap in enumerate(gaps):
        ranked.append((gap["priority"] != "required", gap["jd_quote"] in seen, index, gap))
        seen.add(gap["jd_quote"])
    for _, _, _, gap in sorted(ranked)[:5]:
        if len(questions) < 3 and gap["basis"] in {"knowledge", "work"}:
            topic = gap["label"]
            question = (f"What was your contribution to a task involving {topic}?"
                        if gap["basis"] == "work" else
                        f"How would you apply {topic} in this role?")
            questions.append(dict(question=question, reasoning=gap["reason"]))
        actions.append(dict(title=gap["label"], jd=gap["jd_quote"], source=gap["evidence"],
                            priority=gap["priority"], advice=gap["advice"], reason=gap["reason"]))
    # A project stack can be quoted alongside the bullet without claiming that
    # every tool was used for this particular task.
    for action in actions:
        entry = action.get("source")
        if not entry:
            continue
        name = canonical(action["title"])
        project = next((r for r in evidence.bullets if r.get("technologies")
                        and has_term(name, canonical(r["technologies"]))
                        and (r == entry or entry["kind"] != "bullet")), None)
        if not project:
            continue
        action.update(source=project, reason="The project lists the technology. Confirm how it contributed to the task.",
                      advice="Keep the project tools alongside the task. Only describe direct use you can confirm.",
                      rewrite=project["text"].rstrip(".") + ". Project stack: " + project["technologies"].rstrip(".") + ".")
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
    return dict(score=score, estimate=estimate, rubric="Job match v4", earned=earned, possible=possible, requirements=items,
                vacancy=vacancy or {}, parsing_checks=checks, breakdown=breakdown, unreviewed=unreviewed, note=note,
                dimensions=cards, overview=overview(items, gaps, evidence, score is None, unreviewed),
                quality=health, actions=actions[:5], missing_keywords=missing,
                dimension_scores=dict(keyword_match=score, **health["dimensions"]),
                red_flags=[f"Required evidence missing · {x['label']}" for x in gaps
                           if x["priority"] == "required" and x["status"] == "missing"] + health["red_flags"],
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
    evidence = telemetry.timed("evidence", read_resume, resume_text, project_context=True)
    vacancy, lines, sections = telemetry.timed("job_extraction", posting, job_description, evidence)
    if not lines:
        return dict(build_report(evidence, lines, [], sections, vacancy), status="unscored")
    numbered = [[i, sections[i], line] for i, line in enumerate(lines)]
    # Never send the candidate's resume to the extraction model.
    try:
        extracted = ai_gateway.generate(service="ats_scanner", payload={"job_lines": numbered}, owner_id=owner,
                                        instructions=load_prompt("evaluate", "prompt_evaluate.txt"),
                                        response_schema=Requirements, parser=parse_requirements).data
    except HTTPException as error:
        if error.status_code not in {429, 502, 503, 504}:
            raise
        delay = (error.headers or {}).get("Retry-After")
        report = build_report(evidence, lines, [], sections, vacancy, preview=True)
        telemetry.count("local_review")
        message = ("Gemini could not complete the extraction. We checked the posting locally."
                   if report["requirements"] else "We could not extract enough requirements. Try again later.")
        return dict(report, status="local", note=message, retry_at=int(time.time()) + int(delay)
                    if delay and str(delay).isdigit() else None)
    report = telemetry.timed("scoring", build_report, evidence, lines, extracted.requirements,
                             sections, vacancy, preview=extracted._incomplete or not extracted.requirements)
    return dict(report, status="verified" if report["score"] is not None else "unscored")
