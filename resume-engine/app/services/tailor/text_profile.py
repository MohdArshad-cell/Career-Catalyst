"""Map unambiguous text sections while retaining review locations for uncertain entries."""
import re

HEADINGS = {
    "summary": "summary", "professional summary": "summary", "profile": "summary",
    "skills": "skills", "technical skills": "skills", "core competencies": "skills",
    "experience": "experience", "work experience": "experience",
    "professional experience": "experience", "employment history": "experience",
    "education": "education", "academic background": "education",
    "projects": "projects", "selected projects": "projects",
    "certifications": "certifications", "licenses": "custom",
    "publications": "custom", "volunteer experience": "custom", "awards": "custom",
}
BULLET = re.compile(r"^\s*(?:[-*•▪‣]|\d+[.)])\s+")
EMAIL = re.compile(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}")
PHONE = re.compile(r"\+?\d[\d ().-]{6,}\d")
DATE = r"(?:[A-Za-z]{3,9} )?\d{4}|\d{1,2}/\d{4}|\d{4}-\d{2}"
DATE_RANGE = re.compile(rf"(?P<start>{DATE})\s*(?:[-–—]|to)\s*(?P<end>{DATE}|present|current)", re.I)


def parse_text(lines):
    resume = {"personal_info": {}, "custom_sections": []}
    warnings = []
    section = None
    current = None
    custom = None
    for fact in lines:
        line = fact.text.strip()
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
                elif PHONE.fullmatch(part) and "phone" not in personal:
                    personal["phone"] = part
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
            dates = DATE_RANGE.fullmatch(parts[-1]) if len(parts) == 3 else None
            if dates and all(parts) and not BULLET.match(line):
                current = {"role": parts[0], "company": parts[1],
                           "startDate": dates["start"], "endDate": dates["end"], "descriptionPoints": []}
                resume.setdefault("experience", []).append(current)
                fact.kind = "role"
                fact.resume_path = f"/experience/{len(resume[section]) - 1}/role"
                fact.text_value = parts[0]
                fact.dates = [dates["start"], dates["end"]]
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
            if not BULLET.match(line):
                current = {"name": content, "descriptionPoints": []}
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
        elif section == "education" and len(parts) == 3 and all(parts):
            fact.kind = "credential"
            resume.setdefault("education", []).append(
                {"degree": parts[0], "institution": parts[1], "endYear": parts[2]}
            )
        elif section == "certifications":
            fact.kind = "credential"
            resume.setdefault("certifications", []).append({"name": content})
        elif section == "custom":
            custom["items"].append({"title": content, "descriptionPoints": []})
            fact.kind = "custom"
        else:
            warnings.append(f"{fact.id}: Confirm degree, institution and year using Degree | Institution | Year.")
    return resume, warnings
