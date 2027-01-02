"""Local evidence shared by Scanner, X-Ray and the cover letter."""
from dataclasses import dataclass
from datetime import date
import re

from fastapi import HTTPException

from .tailor.dates import known_employment_months, month_index
from .tailor.generation import PERSONAL
from .tailor.ingest import import_text
from .tailor.contracts import SourceFact
from .tailor.text_profile import BULLET, EMAIL, HEADINGS, PHONE

FOOTER = re.compile(r"^(?:apply now|save job|share(?: this job)?|privacy policy|cookie settings|"
                    r"all rights reserved|powered by .+|©.*|similar jobs|job search faster)$", re.I)
ADDRESS = re.compile(r"^(?:address|contact|email|phone|mobile|linkedin|github|portfolio|links)\s*:", re.I)
STREET = re.compile(r"\b\d+\s+[\w. -]{1,60}\s(?:road|rd|street|st|avenue|ave|blvd|lane|drive)\b", re.I)


@dataclass
class Evidence:
    contact: dict
    rows: list[dict]
    sections: set[str]
    months: int
    uncertain: bool
    date_issues: list[str]

    @property
    def bullets(self):
        return [r for r in self.rows if r["kind"] == "bullet"]

    def redact(self, value):
        for private in self.contact.values():
            if isinstance(private, str) and len(private.strip()) >= 3:
                value = re.sub(re.escape(private.strip()), "[private]", value, flags=re.I)
        return PERSONAL.sub("[private]", STREET.sub("[private]", value))


def read_resume(text, *, letter_context=False, profile=None, project_context=False):
    try:
        data = profile if profile is not None else import_text(text)
    except (ValueError, RecursionError):
        raise HTTPException(422, "Check the extracted resume or paste a readable copy. No credits used.") from None
    doc = data["resume"]
    contact = dict(doc.get("personal_info") or {})
    if not contact.get("email") and (email := EMAIL.search(text)):
        contact["email"] = email[0]
    jobs = doc.get("experience") or []
    evidence = Evidence(contact, [], set(), known_employment_months(jobs), bool(data["warnings"]), [])
    today = date.today()
    current = today.year * 12 + today.month - 1
    for index, job in enumerate(jobs, 1):
        start = month_index(job.get("startDate"))
        end_text = (job.get("endDate") or "").strip()
        end = current if end_text.casefold() in {"current", "present"} else month_index(end_text)
        if start is None or end is None:
            evidence.date_issues.append(f"Role {index} needs clearer month and year dates to estimate tenure.")
        elif end < start or end > current:
            evidence.date_issues.append(f"Check the date range for role {index}. It was excluded from tenure.")
    section = "other"
    structured = not isinstance(data["source"], str)
    if structured and not data["facts"]:
        raise HTTPException(422, "No recognizable resume fields. Paste the resume as plain text.")
    for fact in data["facts"]:
        if isinstance(fact, dict):
            fact = SourceFact.model_validate(fact)
        line = fact.text.strip()
        if not line:
            continue
        if structured:
            section = (fact.resume_path or "/other").split("/")[1]
        elif line.rstrip(":").casefold() in HEADINGS:
            section = HEADINGS[line.rstrip(":").casefold()]
            continue
        elif line.endswith(":") and len(line.split()) <= 6 and not BULLET.match(line):
            section = "custom"
            continue
        kind = fact.kind
        if section == "personal_info" or ADDRESS.match(line) or PHONE.fullmatch(line):
            continue
        if kind == "contact" and not BULLET.match(line):
            if section == "other" and re.match(r"(?i)^(?:built|developed|managed|worked|responsible|designed|tested|implemented|created)\b", line):
                kind = "bullet"
            elif section == "other" and re.match(r"(?i)^(?:skills|languages|frameworks|tools|technologies)\s*:", line):
                kind = "skill"
            else:
                continue
        if BULLET.match(line) and section != "skills":
            kind = "bullet"
        if section == "skills":
            kind = "skill"
        if letter_context and section == "achievements":
            kind = "custom"
        if structured and section in {"experience", "projects"} and kind == "unclassified":
            continue
        value = BULLET.sub("", line, count=1) if kind == "bullet" else line
        if kind == "role":
            value = fact.text_value or line
        if not value.strip():
            continue
        context = section.replace("_", " ").title()
        details = {}
        path = (fact.resume_path or "").strip("/").split("/")
        if len(path) >= 2 and path[0] in {"experience", "projects"} and path[1].isdigit():
            entry = doc[path[0]][int(path[1])]
            context = " · ".join(str(entry[k]) for k in ("role", "company", "name", "startDate", "endDate")
                                 if entry.get(k)) or context
            if project_context and kind == "bullet" and path[0] == "projects":
                details["technologies"] = entry.get("tech_stack")
            if letter_context and kind == "bullet":
                # The display context can contain employment dates and company names.
                # Only expose the role or the associated project's name and stack.
                details = ({"project": entry.get("name"), "technologies": entry.get("tech_stack")}
                           if section == "projects" else {"role": entry.get("role")})
        evidence.sections.add(section)
        evidence.rows.append(dict(id=fact.id, section=section, kind=kind, context=context, text=value,
                                  entry=fact.parent_id if kind == "bullet" else None, **details))
    body = " ".join(row["text"] for row in evidence.rows)
    if (len(re.findall(r"[^\W\d_]{2,}", body)) < 4 or len(set(body.casefold().split())) < 4
            or text.count("\ufffd") > max(2, len(text) // 100)
            or len(re.findall(r"\(cid:\d+\)", text)) > 2
            or sum(c.isalpha() for c in body) < len(body) * .3):
        raise HTTPException(422, "Too little readable resume evidence. Review the extracted text before continuing.")
    return evidence


def job_lines(text, evidence):
    if len(text) > 40000:
        raise HTTPException(413, "Keep the job description within 40,000 characters.")
    rows, seen = [], set()
    for line in text.splitlines():
        line = line.strip()
        if not line or FOOTER.fullmatch(line) or ADDRESS.match(line):
            continue
        line = evidence.redact(line)
        if line == "[private]" or line in seen:
            continue
        rows.append(line)
        seen.add(line)
    return rows
