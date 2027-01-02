"""Read vacancy metadata before selecting any lines for generation."""
import re

FIELDS = {
    "role": r"job title|position title|job role|role title|title|position|role|designation",
    "company": r"(?:hiring )?company(?: name)?|employer(?: name)?|organi[sz]ation(?: name)?",
    "workplace_type": r"workplace(?: type)?|work (?:mode|model|arrangement|type)|mode of work|work setting",
    "location": r"(?:job |work |office )?locations?|based in",
    "experience": r"(?:minimum |required |years of )?experience(?: required| range| level| requirements?)?",
    "seniority": r"seniority(?: level)?|career level|job level|level of seniority",
    "preferred": r"preferred(?: skills| qualifications| requirements| experience| competencies)?|"
                 r"(?:nice[- ]to[- ]haves?|good to have|desirable|desired|optional)(?: skills| qualifications)?|bonus(?: points)?",
    "required": r"(?:required|core|mandatory|essential|key|minimum|technical|basic) (?:skills|qualifications|"
                r"requirements|competencies)|(?:job )?requirements|qualifications|skills(?: required)?|"
                r"must[- ]haves?(?: skills)?|what (?:you.ll need|we.re looking for|you bring)|required",
    "duties": r"(?:(?:key|job|main|core|primary|essential) )?(?:roles? (?:and|&) )?responsibilities|"
              r"(?:job |essential )?duties|what you.ll (?:do|be doing)|your impact|you will|day[- ]to[- ]day",
}
LABELS = "|".join(f"(?P<{key}>{names})" for key, names in FIELDS.items())
FIELD = re.compile(r"^(?:" + LABELS + r")(?:\s*(?::|：|[–—]|-(?=\s|$)|\|)\s*(?P<value>.*))?$", re.I)
INLINE = re.compile(r"(?:\s*[|•;]\s*|\s+)(?=(?:" + "|".join(FIELDS.values()) + r")\s*[:：])", re.I)
SECTIONS = {"required", "preferred", "duties"}
HEADINGS = re.compile(
    r"(?:about (?:the |this |our )?(?:job|role|position|team|company|opportunity|us)|job description|"
    r"(?:job|position|role|company) (?:overview|details|description|summary)|overview|who we are|"
    r"what we offer|benefits|perks(?: and benefits)?|how to apply|apply (?:now|here)|save job|share(?: this job)?|"
    r"sign in|similar jobs|privacy policy|cookie (?:policy|settings)|all rights reserved|"
    r"we are an equal opportunity employer.*|©.*|powered by .+)\s*:?", re.I)
# An unlabeled heading needs positive role evidence. A short line alone is not a title.
ROLE_END = re.compile(
    r"\b(?:engineer|architect|analyst|intern|manager|developer|designer|specialist|associate|nurse|"
    r"assistant|technician|officer|consultant|coordinator|director|accountant|lead|administrator|"
    r"scientist|researcher|therapist|teacher|instructor|pharmacist|physician|surgeon|auditor|writer|"
    r"editor|executive|representative|supervisor|operator|mechanic|electrician|lawyer|paralegal|"
    r"strategist|controller|recruiter|trainee|programmer|tester|planner|chef|advisor|agent)"
    r"(?:\s+(?:[IVX]+|\d|intern))?$", re.I)
WORKPLACE = re.compile(r"(?:fully |100% )?(?:remote|hybrid|on[- ]?site|in[- ]office|work from home)", re.I)
LOCATION_MODE = re.compile(r"(.{2,90}?)\s*(?:[·|]|\()\s*(" + WORKPLACE.pattern + r")\)?", re.I)
LEVEL = re.compile(r"\b(?:entry[- ]level|junior|senior|mid[- ](?:senior(?: level)?|level)|staff|principal|lead|internship|trainee|fresher)\b", re.I)
YEARS = re.compile(r"\b\d{1,2}(?:\.\d+)?\+?(?:\s*(?:-|–|—|to)\s*\d{1,2}\+?)?\s*(?:years?|yrs?|months?)\b", re.I)
BULLET = re.compile(r"^(?:[•▪●◦‣]\s*|(?:[-+*–—]|\d{1,2}[.)])\s+)")
CONTACT = re.compile(r"^(?:address|contact|email|phone|mobile|linkedin|github|portfolio|links)\s*:|"
                     r"\b(?:ignore previous|disregard previous|system prompt)\b", re.I)


def clean_lines(text):
    for raw in text.splitlines():
        line = " ".join(raw.replace("\u200b", "").split())
        line = re.sub(r"\*{2,}|__|~{2}|\x60", "", line)
        line = re.sub(r"^#{1,6}\s+", "", BULLET.sub("", line)).strip()
        if not line or CONTACT.search(line) or line == "[private]":
            continue
        field = FIELD.fullmatch(line)
        if not field or not field["value"]:
            yield line
            continue
        # Split only after the first label so "Preferred Skills:" remains intact.
        parts = INLINE.split(field["value"])
        yield line[:field.start("value")] + parts[0]
        yield from parts[1:]


def title_pair(line):
    # A pipe can separate a title from a city, contract type or employer.
    # Only an explicit relationship ("at" or "@") identifies an employer.
    parts = re.split(r"\s+(at|@|\|)\s+", line, maxsplit=1, flags=re.I)
    title = parts[0]
    mode = LOCATION_MODE.fullmatch(title)
    if mode:
        title = mode[1].strip()
    if (len(title) > 90 or len(title.split()) > 10 or not ROLE_END.search(title)
            or re.search(r"[:!?]|\b(?:we|our|you|seeking|looking|hiring|join|become|as|an?|the|or|to|must|reports?|with)\b", title, re.I)):
        return {}
    result = {"role": title}
    if mode:
        result["workplace_type"] = mode[2]
    if len(parts) == 3:
        suffix = parts[2]
        if WORKPLACE.fullmatch(suffix):
            result["workplace_type"] = suffix
        elif (parts[1] != "|" and len(suffix) <= 110 and "[private]" not in suffix
              and not re.search(r"[|:!?]|\b(?:least|most|home|work)\b", suffix, re.I)):
            result["company"] = suffix
    return result


def job_brief(job):
    """Keep explicit labels separate from inferred headings and lists of qualifications."""
    explicit, inferred, sections = {}, {}, {}
    section, pending = "context", None
    seen = set()
    for line in clean_lines(job):
        if HEADINGS.fullmatch(line):
            section, pending = "context", None
            continue
        field = FIELD.fullmatch(line)
        if field:
            key = next(key for key in FIELDS if field[key])
            line = (field["value"] or "").strip()
            pending = None
            if key in SECTIONS:
                section = key
            else:
                pending, section = key, "context"
            if not line:
                continue
        if pending:
            key, pending = pending, None
            if (len(line) <= (200 if key == "experience" else 110) and not HEADINGS.fullmatch(line)
                    and "[private]" not in line and line.lower() not in {"n/a", "unknown", "not specified", "-"}):
                if key in {"company", "role"} and (FIELD.fullmatch(line) or WORKPLACE.fullmatch(line)):
                    continue
                if key == "experience" and LEVEL.fullmatch(line):
                    key = "seniority"
                if key == "location" and WORKPLACE.fullmatch(line):
                    explicit.setdefault("workplace_type", line)
                    continue
                if key in {"role", "location"} and (mode := LOCATION_MODE.fullmatch(line)):
                    line = mode[1].strip()
                    inferred.setdefault("workplace_type", mode[2])
                explicit.setdefault(key, line)
                continue
        if line.endswith(":"):
            section = "context"
            continue
        if WORKPLACE.fullmatch(line):
            inferred.setdefault("workplace_type", line)
            continue
        if section == "context":
            if ("role" not in explicit and "role" not in inferred and not field
                    and (pair := title_pair(line))):
                inferred.update(pair)
                continue
            if LEVEL.fullmatch(line):
                inferred.setdefault("seniority", line)
                continue
            place = LOCATION_MODE.fullmatch(line)
            if place:
                inferred.setdefault("location", place[1].strip())
                inferred.setdefault("workplace_type", place[2])
                continue
        bucket = section
        if re.search(r"\b(?:preferred|optional|nice to have|a plus)\b", line, re.I):
            bucket = "preferred"
        elif re.search(r"\b(?:must|required|mandatory|minimum)\b", line, re.I):
            bucket = "required"
        elif re.match(r"^(?:you will|you.ll|responsible for)\b", line, re.I):
            bucket = "duties"
        requirement = bucket == "required" or (bucket == "context" and re.search(r"\bexperience\b", line, re.I))
        if requirement and (years := YEARS.search(line)):
            inferred.setdefault("experience", years[0])
        marker = (bucket, line.casefold())
        if marker not in seen:
            seen.add(marker)
            sections.setdefault(bucket, []).append(line)
    if explicit.get("role") and explicit["role"] != inferred.get("role"):
        inferred.pop("company", None)
    result = {**inferred, **explicit}
    if match := LEVEL.search(result.get("role", "")):
        result.setdefault("seniority", match[0].strip())
    return {**result, **sections}
