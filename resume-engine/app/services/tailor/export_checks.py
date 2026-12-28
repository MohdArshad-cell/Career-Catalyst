"""Check the text of the rendered download against the approved preview content."""
from collections import Counter
import re
import unicodedata

import pymupdf
from .links import destinations, pdf_destinations


def normalize(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"[\u2018\u2019]", "'", text)
    text = re.sub(r'[\u201c\u201d]', '"', text)
    text = re.sub(r"[\u2010-\u2015\u2212]+", "-", text)
    text = re.sub(r"-\s*\n\s*(?=[a-z])", "", text)
    return " ".join(text.replace("\u00ad", "").split())


STANDARD_HEADINGS = {
    "summary", "professional summary", "experience", "professional experience", "work experience",
    "projects", "technical projects", "skills", "technical skills", "education", "certifications",
    "achievements", "achievements & awards", "awards",
}


def section_text(text, names, headings):
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if normalize(line) in names), None)
    if start is None:
        return ""
    stop = next((i for i in range(start + 1, len(lines)) if normalize(lines[i]) in headings), len(lines))
    return normalize("\n".join(lines[start + 1:stop]))


def check_pdf(pdf, resume):
    issues = []
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        pages = len(document)
        if set(destinations(resume)) - set(pdf_destinations(document)):
            issues.append("A contact or source link is missing or changed.")
        segments = []
        for page in document:
            # Decode the glyphs once, retaining out-of-bounds spans for the clipping check.
            text_page = page.get_textpage(clip=pymupdf.INFINITE_RECT(), flags=pymupdf.TEXTFLAGS_TEXT)
            segments.append(text_page.extractText())
            text_objects = text_page.extractDICT()
            bounds = page.rect + (-2, -2, 2, 2)
            if any(not bounds.contains(span["bbox"])
                   for block in text_objects["blocks"] if block["type"] == 0
                   for line in block["lines"] for span in line["spans"] if span["text"].strip()):
                issues.append(f"Page {page.number + 1}: Check text near the page boundary.")
    raw = "\n".join(segments)
    visible = normalize(raw)
    headings = STANDARD_HEADINGS | {normalize(section["heading"]) for section in resume.get("custom_sections") or []}
    experience = section_text(raw, {"experience", "work experience", "professional experience"}, headings)
    project_text = section_text(raw, {"projects", "technical projects"}, headings)
    if not visible:
        issues.append("No readable text was found in the exported PDF.")

    def check(value, location, region=visible):
        if value and normalize(value) not in region:
            issues.append(f"{location}: The exported text is missing or changed.")

    if resume.get("summary"):
        check(resume["summary"], "Summary")
    contact = resume.get("personal_info") or {}
    for field in ("fullName", "email", "phone", "address"):
        check(contact.get(field), "Contact " + field)

    position = 0
    # Find the complete ordered employer/title sequence before checking the bullets
    # and dates in each entry. This guards against metrics moving between employers.
    entries = []
    for number, job in enumerate(resume.get("experience") or [], start=1):
        company = normalize(job.get("company") or "")
        role = normalize(job.get("role") or "")
        metadata = [re.escape(normalize(job[field])) for field in ("startDate", "endDate", "location")
                    if job.get(field)]
        separators = [r"[\s,|\-]"] + metadata
        gap = "(?:" + "|".join(separators) + ")+"
        employer, title = re.escape(company), re.escape(role)
        header = (re.compile(r"(?<!\w)(?:" + employer + gap + title + "|" + title + gap + employer + r")(?!\w)")
                  .search(experience, position)) if company and role else None
        if not header:
            issues.append(f"Experience entry {number}: Employer or title could not be recovered in order.")
            continue
        position = header.end()
        entries.append((number, job, header.start()))

    for index, (number, job, start) in enumerate(entries):
        end = entries[index + 1][2] if index + 1 < len(entries) else len(experience)
        entry_text = experience[start:end]
        for field in ("startDate", "endDate", "location"):
            check(job.get(field), f"Experience entry {number} {field}", entry_text)
        for bullet, count in Counter(normalize(item) for item in job.get("descriptionPoints") or []).items():
            if entry_text.count(bullet) < count:
                issues.append(f"Experience entry {number}: An approved bullet is missing or changed.")
                break

    project_position = 0
    located_projects = []
    for index, project in enumerate(resume.get("projects") or [], start=1):
        name = normalize(project.get("name") or "")
        start = project_text.find(name, project_position) if name else -1
        if start < 0:
            issues.append(f"Project {index}: The approved project title is missing or out of order.")
            continue
        located_projects.append((index, project, start))
        project_position = start + len(name)
    for offset, (index, project, start) in enumerate(located_projects):
        end = located_projects[offset + 1][2] if offset + 1 < len(located_projects) else len(project_text)
        region = project_text[start:end]
        for field in ("tech_stack", "startDate", "endDate"):
            check(project.get(field), f"Project {index} {field}", region)
        for text, count in Counter(normalize(item) for item in project.get("descriptionPoints") or []).items():
            if region.count(text) < count:
                issues.append(f"Project {index}: An approved bullet is missing or changed.")
                break

    for section, fields in (
        ("skills", ("name", "value")),
        ("achievements", ("description",)),
        ("education", ("degree", "institution", "location", "endYear", "startYear", "year", "grade", "coursework")),
        ("certifications", ("name", "issuer", "date")),
    ):
        for index, item in enumerate(resume.get(section) or [], start=1):
            for field in fields:
                check(item.get(field), f"{section.capitalize()} entry {index} {field}")
            for text in item.get("descriptionPoints") or []:
                check(text, f"{section.capitalize()} entry {index} bullet")

    for section in resume.get("custom_sections") or []:
        check(section.get("heading"), "Custom section heading")
        for item in section["items"]:
            for field in ("title", "subtitle", "date"):
                check(item.get(field), f"Custom section {field}")
            for text in item.get("descriptionPoints") or []:
                check(text, "Custom section bullet")
    for section in resume.get("source_sections") or []:
        check(section["heading"], "Original section")
        for line in section["lines"]:
            check(line, "Original entry")
    return pages, visible, list(dict.fromkeys(issues))


def layout_advisories(pdf, resume):
    """Flag probable layout issues without cutting or rewriting candidate content."""
    warnings = []
    contact = resume.get("personal_info") or {}
    if not contact.get("email") and not contact.get("phone"):
        warnings.append("No email address or phone number was supplied.")
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        for page in document:
            blocks = [block for block in page.get_text("blocks") if block[6] == 0 and block[4].strip()]
            if not blocks:
                warnings.append(f"Page {page.number + 1} has no searchable text.")
                continue
            spans = [span for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)["blocks"]
                     for line in block.get("lines", []) for span in line["spans"] if span["text"].strip()]
            if any(span["size"] < 8 and len(span["text"]) > 12 for span in spans):
                warnings.append(f"Page {page.number + 1} contains unusually small text.")
            for block in blocks:
                lines = block[4].strip().splitlines()
                if len(lines) > 1 and len(lines[-1].split()) == 1 and len(lines[-2]) > 60:
                    warnings.append(f"Page {page.number + 1} may have a single-word line ending.")
                    break
            blocks.sort(key=lambda block: block[1])
            if any(second[1] - first[3] > page.rect.height * .16 for first, second in zip(blocks, blocks[1:])):
                warnings.append(f"Page {page.number + 1} has a large gap between sections.")
            bottoms = [block[3] for block in blocks]
            tops = [block[1] for block in blocks]
            if len(document) > 1 and max(bottoms) - min(tops) < page.rect.height * 0.23:
                warnings.append(f"Page {page.number + 1} has substantial unused space.")
            if page.number < len(document) - 1 and max(bottoms) < .68 * page.rect.height:
                warnings.append(f"Page {page.number + 1} may have an early page break.")
            last_line = next((line.strip() for line in reversed(page.get_text().splitlines()) if line.strip()), "")
            if normalize(last_line) in STANDARD_HEADINGS:
                warnings.append(f"Page {page.number + 1} may end with an isolated section heading.")
    return warnings
