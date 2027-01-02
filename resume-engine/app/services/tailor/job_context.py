"""Local vacancy extraction. Keep candidate facts and job requirements separate."""
import html
import re

FIELDS = {
    "role": r"(?:job |position |role )?title|job role|(?:your )?(?:position|role)|designation",
    "company": r"(?:hiring )?company(?: name)?|employer(?: name)?|organi[sz]ation(?: name)?",
    "workplace_type": r"workplace(?: type)?|work (?:mode|model|arrangement|type)|mode of work|work setting",
    "employment_type": r"(?:employment|contract|job|position) type|employment status",
    "location": r"(?:job |work |office )?locations?|based in",
    "experience": r"(?:minimum |required |years of )?experience(?: required| range| level| requirements?)?",
    "seniority": r"seniority(?: level)?|career level|job level|level of seniority",
    "preferred": r"(?:preferred|nice[- ]to[- ]haves?|good to have|desirable|desired|optional)"
                 r"(?: skills| qualifications| requirements| experience| competencies)?|bonus(?: points)?",
    "required": r"(?:(?:required|core|mandatory|essential|key|minimum|technical|basic|job) )?"
                r"(?:skills|qualifications|requirements|competencies)(?: (?:&|and) (?:skills|qualifications|experience))?"
                r"|skills required|must[- ]haves?(?: skills)?|what (?:you(?:.ll| will) (?:need|bring)|we.re looking for|you bring)"
                r"|who you are|required",
    "attributes": r"(?:key |professional |personal )?attributes(?: of the ideal candidate)?|soft skills|ideal candidate",
    "technologies": r"(?:key |required )?technologies|tech(?:nology)? stack|tools (?:&|and) technologies",
    "duties": r"(?:(?:key|job|main|core|primary|essential) )?(?:roles? (?:and|&) )?responsibilities"
              r"(?: (?:&|and) duties)?|(?:job |essential )?duties|what you(?:.ll| will) (?:do|be doing)"
              r"|your impact|you will|day[- ]to[- ]day",
}
LABELS = "|".join(f"(?P<{key}>{names})" for key, names in FIELDS.items())
FIELD = re.compile(r"^(?:" + LABELS + r")(?:\s*(?::|：|[–—]|-(?=\s|$)|\|)\s*(?P<value>.*))?$", re.I)
INLINE = re.compile(r"(?:\s*[|•;]\s*|\s+)(?=(?:" + "|".join(FIELDS.values()) + r")\s*[:：])", re.I)
SECTIONS = {"required", "preferred", "duties", "attributes", "technologies"}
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
BULLET = re.compile(r"^(?:[•▪●◦‣✔✓►◆➤]\s*|(?:[-+*–—]|\d{1,2}[.)])\s+)")
CONTACT = re.compile(r"^(?:address|contact|email|phone|mobile|linkedin|github|portfolio|links)\s*:|"
                     r"\b(?:ignore previous|disregard previous|system prompt)\b", re.I)


EMPLOYMENT = re.compile(r"(?:full[- ]time|part[- ]time|permanent|temporary|contract(?:or)?|internship|freelance)", re.I)
# Standalone recruiting-policy headings may introduce several paragraphs.
NOTICE = re.compile(
    r"(?:(?:our|candidate|applicant|recruitment|data) )?(?:equal (?:employment )?opportunity(?: employer| statement)?|"
    r"privacy (?:notice|policy|statement)|legal disclaimer|recruitment agenc(?:y|ies)(?: notice)?|"
    r"(?:pre[- ]employment )?background (?:screening|checks?)(?: policy)?|"
    r"(?:use of )?(?:artificial intelligence|ai) (?:in|for) (?:hiring|recruitment)|"
    r"(?:ai|recruitment) disclosure|compensation (?:policy|and benefits)|cookie (?:notice|policy|settings)|"
    r"how to apply|benefits|what we offer|apply (?:now|here)|notice to (?:recruiters|agencies)|"
    r"recruitment (?:privacy|process) notice|pay transparency|disclaimer|eeo statement)\s*:?", re.I)
NOISE = re.compile(
    r"^(?:please (?:apply|submit|click|review our privacy)|click (?:here|to apply)|no (?:agencies|recruiters)|"
    r"we (?:do not accept unsolicited|are committed to equal|(?:may )?use (?:ai|artificial intelligence) (?:to|in))|"
    r"(?:this (?:site|website)|we) use cookies|all (?:qualified )?applicants will receive|"
    r"(?:please see |read )?(?:our |the )?(?:candidate |applicant )?privacy (?:policy|notice)\b|"
    r"(?:employment|this position|this offer) is (?:subject to|contingent on) .*(?:screening|background)|"
    r"(?:successful candidates|employment (?:is|will be)|offers? (?:is|are)) .*background (?:check|screening)|"
    r"(?:actual |total )?(?:pay|compensation|salary) (?:may vary|depends|is based|range)|"
    r"(?:we are|[\w &.,'-]+ is) an equal (?:employment )?opportunity|join (?:us|our team)\b|"
    r"(?:easy apply|show more|show less|save|apply|back to jobs|view all jobs)$)", re.I)
ABOUT = re.compile(r"about\s+(.{2,80}?)\s*:?", re.I)
DESCRIPTION = re.compile(r"([A-Z][\w&.'-]*(?: [A-Z][\w&.'-]*){0,4}) is (?:an?|the) (?:[\w-]+ ){0,6}"
                         r"(?:company|organi[sz]ation|provider|manufacturer|platform|firm|bank)\b")
BUSINESS = re.compile(r"\b(?:provid\w*|deliver\w*|build\w*|develop\w*|manufactur\w*|operat\w*|"
                      r"products?|services?|customers?|solutions?|platform|speciali[sz]\w*|software)\b", re.I)
TECH = re.compile(r"(?<![\w.])(?:C\+\+|C#|\.NET|Node\.js|CI/CD|Java(?: \d+(?:/\d+)*)?|Spring (?:Boot|MVC|Framework)|"
                  r"Python|FastAPI|PostgreSQL|MySQL|JUnit|Mockito|Redis|Docker|Kafka|Kubernetes|REST(?:ful)?|"
                  r"SOAP|ERP|SQL|AWS|Azure|React|JavaScript|TypeScript|Tableau|Power BI|MATLAB|AutoCAD|SolidWorks)(?!\w)", re.I)


def normalized_lines(text):
    text = html.unescape(text)
    text = re.sub(r"[\w.+-]+@[\w.-]+\.\w+|(?:https?://|www\.)\S+", "[private]", text, flags=re.I)
    text = re.sub(r"\\r\\n|\\[rn]|<\s*/?\s*(?:br|p|li|ul|div|h[1-6])\b[^>]*>", "\n", text, flags=re.I)
    text = re.sub(r"</?(?:b|strong|em|i|span|a)\b[^>]*>", "", text, flags=re.I)
    for raw in text.splitlines():
        yield raw.rstrip(" \t\\").replace("\u200b", "")


def clean_lines(text):
    for raw in normalized_lines(text):
        line = " ".join(raw.split())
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
    business_size = 0
    for line in clean_lines(job):
        if (section in {"duties", "required", "preferred"}
                and re.fullmatch(r"(?:background (?:screening|checks?)|compensation policy)", line, re.I)):
            # A bare list item can itself be a required competency.
            sections.setdefault(section, []).append(line)
            continue
        if NOTICE.fullmatch(line):
            section, pending = "notice", None
            continue
        if NOISE.search(line):
            continue
        if re.fullmatch(r"about (?:us|(?:the |our )?company):?|who we are:?|company overview:?", line, re.I):
            section, pending = "business", None
            continue
        if HEADINGS.fullmatch(line):
            section, pending = "context", None
            continue
        if field := re.match(r"^(?:role overview|job summary|about the role|job description)\s*:\s*(.+)$", line, re.I):
            line, section, pending = field[1], "context", None
        if about := ABOUT.fullmatch(line):
            name = about[1]
            if (name[0].isupper() and len(name.split()) <= 5 and not ROLE_END.search(name)
                    and (len(name.split()) == 1 or re.search(r"\b(?:Inc|LLC|Ltd|Corp|Group|Bank|Technologies|Systems|Solutions)\b", name, re.I))
                    and not re.search(r"\b(?:the|your|our|this|me|you|benefits|position|role|jobs?|team|candidate|work|products?|department|opportunity|privacy|compensation|hiring|culture|careers|services|company|business|qualifications|responsibilities)\b", name, re.I)):
                inferred.setdefault("company", name)
            section, pending = "business", None
            continue
        field = FIELD.fullmatch(line)
        if field:
            key = next(key for key in FIELDS if field[key])
            line = (field["value"] or "").strip()
            pending = None
            if key == "experience" and field[key].casefold() == "required experience":
                section = "required"
            elif key in SECTIONS:
                section = key
            else:
                pending, section = key, "context"
            if not line:
                continue
        if section == "notice":
            continue
        if pending == "role" and not field and re.match(
                r"(?i)^(?:you\b|we\b|assist|build|deliver|develop|design|manage|provide|support the|work with)\s", line):
            section, pending = "duties", None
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
        if section in {"business", "context"}:
            description = DESCRIPTION.match(line)
            if description and not re.match(r"(?i)^(?:this|that|it|we|there|your|their|our|the|a|an)\b", description[1]):
                inferred.setdefault("company", description[1])
                section = "business"
            if section == "business" and re.match(r"(?i)^(?:you will|you.ll|we are (?:hiring|looking for)|responsible for)\b", line):
                section = "context"
            if section == "business":
                previous = sections.get("business", [])
                continuation = previous and not previous[-1].endswith((".", "!", "?"))
                if not BUSINESS.search(line) and not description and not continuation:
                    continue
                if len(line) > 420:
                    line = re.split(r"(?<=[.!?])\s+", line, maxsplit=1)[0]
                if business_size + len(line) > 420:
                    continue
                business_size += len(line)
        if line.endswith(":"):
            section = "context"
            continue
        if EMPLOYMENT.fullmatch(line):
            inferred.setdefault("employment_type", line)
            if line.lower() != "internship":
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
        if bucket != "business" and re.search(r"\b(?:preferred|optional|nice to have|a plus)\b", line, re.I):
            bucket = "preferred"
        elif bucket != "business" and re.search(r"\b(?:must|required|mandatory|minimum)\b", line, re.I):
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
    if explicit.get("role") and inferred.get("role") and explicit["role"] != inferred["role"]:
        inferred.pop("company", None)
    result = {**inferred, **explicit}
    if match := LEVEL.search(result.get("role", "")):
        result.setdefault("seniority", match[0].strip())
    # Index technology mentions without losing the required/preferred distinction.
    # A labeled stack already carries the employer's exact spelling and grouping.
    if "technologies" not in sections:
        terms = {}
        for key in ("required", "duties", "preferred", "context"):
            for line in sections.get(key, ()):
                for term in TECH.findall(line):
                    terms.setdefault(term.casefold(), term)
        if terms:
            sections["technologies"] = list(terms.values())
    return {**result, **sections}


def compact_job(brief):
    """Keep the local technology index out of the prompt when it duplicates source lines."""
    terms = brief.get("technologies")
    if terms:
        text = " ".join(line for key in ("required", "duties", "preferred", "context")
                        for line in brief.get(key, ())).casefold()
        if all(term.casefold() in text for term in terms):
            return {key: value for key, value in brief.items() if key != "technologies"}
    return brief
