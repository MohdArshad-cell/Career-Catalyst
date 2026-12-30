"""Map unambiguous text sections while retaining review locations for uncertain entries."""
import re
from .links import add_links, link_row

HEADINGS = {
    "summary": "summary", "professional summary": "summary", "profile": "summary",
    "skills": "skills", "technical skills": "skills", "core competencies": "skills",
    "experience": "experience", "work experience": "experience",
    "professional experience": "experience", "employment history": "experience",
    "education": "education", "academic background": "education",
    "projects": "projects", "selected projects": "projects", "technical projects": "projects",
    "achievements": "achievements", "key achievements": "achievements",
    "certifications": "certifications", "licenses": "custom",
    "publications": "custom", "research & publications": "custom",
    "research and publications": "custom", "volunteer experience": "custom", "awards": "custom",
}
BULLET = re.compile(r"^\s*(?:[-*•▪‣]|\d+[.)])\s+")
EMAIL = re.compile(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}")
PHONE = re.compile(r"\+?\d[\d ().-]{6,}\d")
DATE = r"(?:[A-Za-z]{3,9} )?\d{4}|\d{1,2}/\d{4}|\d{4}-\d{2}"
DATE_RANGE = re.compile(rf"(?P<start>{DATE})\s*(?:[-–—]|to)\s*(?P<end>{DATE}|present|current)", re.I)


ROLE = re.compile(r"\b(?:engineer|developer|analyst|designer|manager|intern|consultant|specialist|lead|"
                  r"coordinator|assistant|associate|officer|technician|researcher|architect|director)\b", re.I)
DEGREE = re.compile(r"^(?:bachelor|master|doctor|ph\.?d\b|diploma|[bm]\.?\s?(?:tech|sc|eng|ba|ca|e|s)\b)", re.I)
LOCATION = re.compile(r"(?:remote|hybrid|on[- ]site|[\w .'-]+, [\w .'-]+)", re.I)
COURSEWORK = re.compile(r"^(?:relevant\s+)?coursework\s*:\s*(?P<courses>.+)$", re.I)


WRAP_END = re.compile(r"(?:[,;:/&(-]|\b(?:and|or|with|using|for|of|in|at|the|to|by|on|across|through|"
                      r"including|integrating|leveraging|via|from|into|between|as|certified))$", re.I)
SCHOOL = re.compile(r"\b(?:university|institute|college|school|polytechnic|academy)\b", re.I)
ACTION = re.compile(r"^(?:built|created|implemented|developed|designed|delivered|integrated|managed|"
                    r"led|improved|increased|reduced|maintained|automated|optimized|collaborated)\s", re.I)


def unwrap_text(text):
    """Rejoin adjacent visual lines before assigning fact offsets or numbering raw edits."""
    rows = text.splitlines()
    result = []
    section = None
    for index, raw in enumerate(rows):
        line = raw.strip()
        prev = result[-1].strip() if result else ""
        following = rows[index + 1].strip() if index + 1 < len(rows) else ""
        heading = HEADINGS.get(line.rstrip(":").casefold())
        if heading:
            section = heading
        elif (section is None and line.count("|") == 1 and (BULLET.match(following) or ACTION.match(following))
              and not EMAIL.search(line) and not PHONE.search(line) and not DATE_RANGE.search(line)):
            section = "projects"
            result.append("Projects")
        elif (section and prev and line and not BULLET.match(line) and not link_row(line)
              and not link_row(prev) and prev.rstrip(":").casefold() not in HEADINGS):
            join = False
            continued = (WRAP_END.search(prev[-32:]) or line[0].islower() or line[0] in ",;)%"
                         or re.match(r"^\d+(?:[.,]\d+)?%", line))
            if (section in {"projects", "experience"} and not BULLET.match(prev)
                    and ("|" in prev or DATE_RANGE.fullmatch(prev)) and ACTION.match(line)
                    and "|" not in line and not DATE_RANGE.search(line)):
                # Some PDF extractors omit the list marker immediately after a header.
                raw = "- " + line
            elif section in {"experience", "projects", "custom"} and BULLET.match(prev):
                # A date or a separate title preceding its own bullets starts a new entry.
                role_header = (section == "experience" and (ROLE.search(line) or ROLE.search(following))
                               and any(DATE_RANGE.fullmatch(value.strip()) for value in rows[index+1:index+3]))
                # A conjunction is common both in titles and wrapped lists. A
                # completed sentence and a new list are stronger title evidence.
                words = [w for w in line.split() if w not in {"and", "or", "for", "of", "the", "with"}]
                title_case = len(words) >= 2 and all(w[0].isupper() for w in words)
                new_list = BULLET.match(following) and (prev.endswith((".", "!", "?")) or title_case)
                title = (section != "experience" and (DATE_RANGE.fullmatch(following) or (
                    not continued and not line.endswith((".", "!", "?")) and len(line.split()) <= 10
                    and (new_list or (not re.search(r"\s(?:and|or|with|using)\s", line)
                                      and (line.istitle() or line.isupper() or BULLET.match(following)))))))
                join = not (role_header or title or "|" in line or DATE_RANGE.fullmatch(line) or line.endswith(":"))
            elif section == "skills":
                join = ":" not in line and "|" not in line
            elif section == "education":
                if COURSEWORK.fullmatch(BULLET.sub("", prev)):
                    join = not (DEGREE.match(line) or "|" in line or SCHOOL.search(line) or line.endswith(":"))
                elif not DEGREE.match(line) and not DATE_RANGE.fullmatch(line):
                    join = (prev.count("|") + line.count("|") == 2 and prev.count("|") < 2
                            and not re.fullmatch(DATE, prev, re.I))
            elif section in {"certifications", "achievements"}:
                join = not line.endswith(":") and (continued or BULLET.match(prev)
                        or (section == "achievements" and line.endswith(".") and not prev.endswith("."))
                        or (section == "certifications" and re.fullmatch(
                            r"(?:Associate|Professional|Practitioner|Architect|Expert|Level [\dIVX]+)", line, re.I)))
            elif section == "summary":
                join = not line.endswith(":") and not BULLET.match(prev)
            if join:
                result[-1] = prev + ("" if line.startswith((",", ";", ")")) else " ") + line
                continue
            if line.endswith(":") and section != "skills":
                section = "custom"
        result.append(raw)
    return "\n".join(result)


def header_lines(lines, index):
    fields = []
    previous = None
    for fact in lines[index:index + 6]:
        line = fact.text.strip()
        if link_row(line):
            break
        if previous is not None and fact.start - previous.end > 2:
            break
        if line.rstrip(":").casefold() in HEADINGS or BULLET.match(line) or line.endswith(":") or "|" in line:
            break
        fields.append(line)
        previous = fact
    return fields


def multiline_role(fields):
    if len(fields) < 3:
        return None
    second, third = fields[1:3]
    if DATE_RANGE.fullmatch(second) and not DATE_RANGE.fullmatch(third):
        company, dates = third, second
    elif DATE_RANGE.fullmatch(third) and not DATE_RANGE.fullmatch(second):
        company, dates = second, third
    else:
        return None
    title = fields[0]
    if not ROLE.search(title) and ROLE.search(company):
        title, company = company, title
    if not ROLE.search(title) or LOCATION.fullmatch(company):
        return None
    location = fields[3] if len(fields) >= 4 and LOCATION.fullmatch(fields[3]) else None
    return [title, company, dates], location, 4 if location else 3


def separate_campus(item):
    """Keep PDF line/column boundaries and avoid guessing ambiguous city names."""
    if item.get("location"):
        return
    school = (item.get("institution") or "").strip()
    if not SCHOOL.search(school):
        return
    place = re.fullmatch(r"(.+?)(?:\s+\|\s+|,\s+|\s+[–—]\s+|\s{2,}|\n)"
                         r"([^,|\n]+,\s*[^,|\n]+)", school)
    if not place:
        # A PDF extractor may collapse the horizontal gap after a complete
        # institution suffix. Restrict the inference to a city/country pair.
        place = re.fullmatch(r"(.+? (?i:institute of technology|college of engineering|university|"
                             r"polytechnic|school of business)) ([A-Z][\w'-]*(?: [A-Z][\w'-]*){0,2}, "
                             r"[A-Z][\w'-]*(?: [A-Z][\w'-]*){0,2})", school)
    if place and SCHOOL.search(place[1]) and LOCATION.fullmatch(place[2]):
        item.update(institution=place[1].strip(), location=place[2].strip())


def multiline_education(fields):
    for count in range(3, len(fields) + 1):
        date_text = fields[count - 1]
        dates = DATE_RANGE.fullmatch(date_text)
        if not dates and not re.fullmatch(DATE, date_text, re.I):
            continue
        metadata = fields[:count - 1]
        location = None
        locations = [i for i, row in enumerate(metadata)
                     if LOCATION.fullmatch(row) and not DEGREE.match(row) and not SCHOOL.search(row)]
        if len(metadata) > 2 and len(locations) == 1:
            location = metadata.pop(locations[0])
        starts = [i for i, field in enumerate(metadata) if DEGREE.match(field)]
        if len(starts) != 1:
            continue
        degree = starts[0]
        if degree:
            institution, program = metadata[:degree], metadata[degree:]
        else:
            school = next((i for i in range(1, len(metadata)) if SCHOOL.search(metadata[i])), 1)
            program, institution = metadata[:school], metadata[school:]
        item = {"degree": " ".join(program), "institution": " ".join(institution),
                "endYear": dates["end"] if dates else date_text}
        if dates:
            item["startYear"] = dates["start"]
        if location:
            item["location"] = location
        return item, count
    return None


def parse_text(lines):
    resume = {"personal_info": {}, "custom_sections": []}
    warnings = []
    section = None
    current = None
    custom = None
    skip_until = 0
    link_labels = set()
    for index, fact in enumerate(lines):
        if index < skip_until:
            continue
        line = fact.text.strip()
        if urls := link_row(line):
            add_links(resume, urls)
            fact.kind = "contact"
            continue
        heading = line.rstrip(":").strip()
        kind = HEADINGS.get(heading.casefold())
        if kind or (line.endswith(":") and len(heading.split()) <= 6 and not BULLET.match(line)):
            section, current, custom = kind or "custom", None, None
            if section == "custom":
                custom = {"heading": heading, "items": []}
                resume["custom_sections"].append(custom)
            continue
        content = BULLET.sub("", line, count=1)
        parts = [part.strip() for part in content.split("|")]
        if section is None:
            personal = resume["personal_info"]
            if not personal and re.fullmatch(r"[\w .’'-]{2,100}", line) and len(line.split()) >= 2:
                personal["fullName"] = line
                fact.kind = "contact"
                continue
            unrecognized = []
            for part in parts:
                if EMAIL.fullmatch(part) and "email" not in personal:
                    personal["email"] = part
                elif PHONE.fullmatch(part) and not DATE_RANGE.fullmatch(part) and "phone" not in personal:
                    personal["phone"] = part
                elif part.casefold() in {"linkedin", "github", "portfolio"}:
                    link_labels.add(part.casefold())
                    continue
                elif re.fullmatch(r"https?://[^\s|]+", part, re.I):
                    key = "portfolio_url"
                    for site in ("linkedin", "github"):
                        if re.match(rf"https?://(?:www\.)?{site}\.com/", part, re.I):
                            key = site
                            break
                    if key in personal:
                        unrecognized.append(part)
                    else:
                        personal[key] = part
                else:
                    unrecognized.append(part)
            if unrecognized:
                warnings.append(f"{fact.id}: Confirm the contact or section for this line.")
            fact.kind = "contact"
        elif section == "summary":
            resume["summary"] = " ".join(filter(None, (resume.get("summary"), content)))
            fact.kind = "summary"
        elif section == "skills":
            category, sep, skills = content.partition(":")
            resume.setdefault("skills", []).append(
                {"name": category, "value": skills.strip()} if sep else {"name": "Skills", "value": content}
            )
            fact.kind = "skill"
            fact.text_value = skills.strip() if sep else content
        elif section == "experience":
            location = None
            header = multiline_role(header_lines(lines, index)) if len(parts) == 1 else None
            if header:
                parts, location, count = header
                skip_until = index + count
            dates = DATE_RANGE.fullmatch(parts[-1]) if len(parts) == 3 else None
            if dates and all(parts) and not BULLET.match(line):
                if ROLE.search(parts[1]) and not ROLE.search(parts[0]):
                    parts[0], parts[1] = parts[1], parts[0]
                current = {"role": parts[0], "company": parts[1],
                           "startDate": dates["start"], "endDate": dates["end"], "descriptionPoints": []}
                resume.setdefault("experience", []).append(current)
                fact.kind = "role"
                fact.resume_path = f"/experience/{len(resume[section]) - 1}/role"
                fact.text_value = parts[0]
                fact.dates = [dates["start"], dates["end"]]
                if location:
                    current["location"] = location
            elif current is not None and BULLET.match(line):
                fact.kind = "bullet"
                fact.parent_id = current_parent
                fact.text_value = content
                fact.resume_path = "/" + section + "/" + str(len(resume[section]) - 1) + (
                    "/descriptionPoints/" + str(len(current["descriptionPoints"]))
                )
                current["descriptionPoints"].append(content)
            else:
                current = None
                warnings.append(f"{fact.id}: Confirm employer and dates using Role | Employer | Start – End.")
            if fact.kind == "role":
                current_parent = fact.id
        elif section == "projects":
            if current and DATE_RANGE.fullmatch(line) and not current.get("startDate"):
                dates = DATE_RANGE.fullmatch(line)
                current.update(startDate=dates["start"], endDate=dates["end"])
            elif not BULLET.match(line):
                current = {"name": content, "descriptionPoints": []}
                if len(parts) == 2 and all(parts):
                    current["name"], current["tech_stack"] = parts
                resume.setdefault("projects", []).append(current)
                fact.kind = "project"
                current_parent = fact.id
            elif current is None:
                warnings.append(f"{fact.id}: Confirm which project this bullet belongs to.")
            else:
                fact.kind = "bullet"
                fact.parent_id = current_parent
                fact.text_value = content
                fact.resume_path = "/" + section + "/" + str(len(resume[section]) - 1) + (
                    "/descriptionPoints/" + str(len(current["descriptionPoints"]))
                )
                current["descriptionPoints"].append(content)
        elif section == "education":
            coursework = COURSEWORK.fullmatch(content)
            if coursework and current is not None and "coursework" not in current:
                current["coursework"] = coursework["courses"]
                continue
            if len(parts) == 4 and all(parts) and (DATE_RANGE.fullmatch(parts[3]) or re.fullmatch(DATE, parts[3], re.I)):
                current = {"degree": parts[0], "institution": parts[1], "location": parts[2], "endYear": parts[3]}
            elif len(parts) == 3 and all(parts):
                current = {"degree": parts[0], "institution": parts[1], "endYear": parts[2]}
            else:
                entry = multiline_education(header_lines(lines, index))
                if not entry:
                    current = None
                    warnings.append(f"{fact.id}: Confirm degree, institution and year using Degree | Institution | Year.")
                    continue
                current, count = entry
                skip_until = index + count
            fact.kind = "credential"
            fact.text_value = current["degree"]
            resume.setdefault("education", []).append(current)
        elif section == "certifications":
            fact.kind = "credential"
            resume.setdefault("certifications", []).append({"name": content})
        elif section == "achievements":
            fact.kind = "custom"
            fact.text_value = content
            resume.setdefault("achievements", []).append({"description": content})
        elif section == "custom":
            if current is None and BULLET.match(line):
                # Unheaded awards and similar list entries need a wrapping paragraph.
                custom["items"].append({"title": content, "standalone": True, "descriptionPoints": []})
                fact.kind = "custom"
                fact.text_value = content
            elif current is not None and BULLET.match(line):
                current["descriptionPoints"].append(content)
                fact.kind = "custom"
                fact.text_value = content
            elif current is not None and DATE_RANGE.fullmatch(line) and "date" not in current:
                current["date"] = line
            else:
                current = {"title": content, "descriptionPoints": []}
                custom["items"].append(current)
                fact.kind = "custom"
    missing = [label for label in sorted(link_labels)
               if not resume["personal_info"].get("portfolio_url" if label == "portfolio" else label)]
    if missing:
        resume["missing_link_labels"] = missing
    return resume, warnings
