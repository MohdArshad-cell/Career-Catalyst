"""Map unambiguous text sections while retaining review locations for uncertain entries."""
import re
from .links import add_links, link_row

HEADINGS = {
    "summary": "summary", "professional summary": "summary", "profile": "summary",
    "skills": "skills", "technical skills": "skills", "core competencies": "skills",
    "experience": "experience", "work experience": "experience",
    "professional experience": "experience", "employment history": "experience",
    "education": "education", "academic background": "education",
    "projects": "projects", "selected projects": "projects",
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


def header_lines(lines, index):
    fields = []
    previous = None
    for fact in lines[index:index + 4]:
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
    location = fields[3] if len(fields) == 4 and LOCATION.fullmatch(fields[3]) else None
    return [title, company, dates], location, 4 if location else 3


def multiline_education(fields):
    for count in (3, 4):
        if len(fields) < count:
            continue
        date_text = fields[count - 1]
        dates = DATE_RANGE.fullmatch(date_text)
        if not dates and not re.fullmatch(DATE, date_text, re.I):
            continue
        metadata = fields[:count - 1]
        degrees = [field for field in metadata if DEGREE.match(field)]
        others = [field for field in metadata if not DEGREE.match(field)]
        if len(degrees) != 1 or (len(others) == 2 and not LOCATION.fullmatch(others[1])):
            continue
        item = {"degree": degrees[0], "institution": others[0],
                "endYear": dates["end"] if dates else date_text}
        if dates:
            item["startYear"] = dates["start"]
        if len(others) == 2:
            item["location"] = others[1]
        return item, count
    return None


def continue_bullet(current, bullet, line):
    if bullet is None or "|" in line or ":" in line or DATE_RANGE.fullmatch(line):
        return False
    if current["descriptionPoints"][-1].endswith((".", "!", "?", ";")):
        return False
    current["descriptionPoints"][-1] += " " + line
    bullet.text_value = current["descriptionPoints"][-1]
    return True


def parse_text(lines):
    resume = {"personal_info": {}, "custom_sections": []}
    warnings = []
    section = None
    current = None
    custom = None
    skip_until = 0
    active_bullet = None
    link_labels = set()
    for index, fact in enumerate(lines):
        if index < skip_until:
            continue
        line = fact.text.strip()
        if urls := link_row(line):
            add_links(resume, urls)
            fact.kind = "contact"
            continue
        if index and fact.start - lines[index - 1].end > 2:
            active_bullet = None
        heading = line.rstrip(":").strip()
        kind = HEADINGS.get(heading.casefold())
        if kind or (line.endswith(":") and len(heading.split()) <= 6 and not BULLET.match(line)):
            section, current, custom = kind or "custom", None, None
            active_bullet = None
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
                active_bullet = None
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
                active_bullet = fact
            elif current is not None and continue_bullet(current, active_bullet, line):
                continue
            else:
                current = None
                active_bullet = None
                warnings.append(f"{fact.id}: Confirm employer and dates using Role | Employer | Start – End.")
            if fact.kind == "role":
                current_parent = fact.id
        elif section == "projects":
            if current and DATE_RANGE.fullmatch(line) and not current.get("startDate"):
                dates = DATE_RANGE.fullmatch(line)
                current.update(startDate=dates["start"], endDate=dates["end"])
                active_bullet = None
            elif not BULLET.match(line):
                # A wrapped sentence can start with a name, acronym or number.
                # Keep standalone titles and pipe-delimited headers distinct.
                if (current and active_bullet and
                        (line[0].islower() or line.endswith((".", "!", "?")) or
                         re.match(r"^\d+(?:[.,]\d+)?%", line) or
                         current["descriptionPoints"][-1].endswith((",", " and", " with", " using"))) and
                        continue_bullet(current, active_bullet, line)):
                    continue
                current = {"name": content, "descriptionPoints": []}
                if len(parts) == 2 and all(parts):
                    current["name"], current["tech_stack"] = parts
                active_bullet = None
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
                active_bullet = fact
        elif section == "education":
            coursework = COURSEWORK.fullmatch(content)
            if coursework and current is not None and "coursework" not in current:
                current["coursework"] = coursework["courses"]
                continue
            if len(parts) == 3 and all(parts):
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
                active_bullet = fact
            elif current is not None and DATE_RANGE.fullmatch(line) and "date" not in current:
                current["date"] = line
            elif current is not None and continue_bullet(current, active_bullet, line):
                continue
            else:
                current = {"title": content, "descriptionPoints": []}
                custom["items"].append(current)
                active_bullet = None
                fact.kind = "custom"
    missing = [label for label in sorted(link_labels)
               if not resume["personal_info"].get("portfolio_url" if label == "portfolio" else label)]
    if missing:
        resume["missing_link_labels"] = missing
    return resume, warnings
