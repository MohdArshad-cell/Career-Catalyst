"""Check the text of the rendered download against the approved preview content."""
from collections import Counter
import re
import unicodedata

import pymupdf


def normalize(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"[\u2018\u2019]", "'", text)
    text = re.sub(r"[\u2010-\u2015\u2212]+", "-", text)
    text = re.sub(r"-\s*\n\s*(?=[a-z])", "", text)
    return " ".join(text.replace("\u00ad", "").split())


def check_pdf(pdf, resume):
    issues = []
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        pages = len(document)
        segments = []
        for page in document:
            segments.append(page.get_text())
            # Extraction can return spans that extend beyond a visible page.
            text_objects = page.get_text("dict", clip=pymupdf.INFINITE_RECT(), flags=pymupdf.TEXTFLAGS_TEXT)
            if any(not (page.rect + (-2, -2, 2, 2)).contains(pymupdf.Rect(span["bbox"]))
                   for block in text_objects["blocks"] if block["type"] == 0
                   for line in block["lines"] for span in line["spans"] if span["text"].strip()):
                issues.append(f"Page {page.number + 1}: Check text near the page boundary.")
    visible = normalize(" ".join(segments))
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

    position = visible.find("experience")
    if resume.get("experience") and position < 0:
        position = 0
    # Find the complete ordered employer/title sequence before checking the bullets
    # and dates in each entry. This guards against metrics moving between employers.
    entries = []
    for number, job in enumerate(resume.get("experience") or [], start=1):
        company = normalize(job.get("company") or "")
        role = normalize(job.get("role") or "")
        start = visible.find(company, position) if company else -1
        title = visible.find(role, start + len(company)) if role and start >= 0 else -1
        if start < 0 or title < 0:
            issues.append(f"Experience entry {number}: Employer or title could not be recovered in order.")
            continue
        position = title + len(role)
        entries.append((number, job, start))

    for index, (number, job, start) in enumerate(entries):
        end = entries[index + 1][2] if index + 1 < len(entries) else len(visible)
        entry_text = visible[start:end]
        for field in ("startDate", "endDate", "location"):
            check(job.get(field), f"Experience entry {number} {field}", entry_text)
        for bullet, count in Counter(normalize(item) for item in job.get("descriptionPoints") or []).items():
            if entry_text.count(bullet) < count:
                issues.append(f"Experience entry {number}: An approved bullet is missing or changed.")
                break

    for section, fields in (
        ("projects", ("name", "tech_stack", "startDate", "endDate")),
        ("skills", ("name", "value")),
        ("achievements", ("description",)),
        ("education", ("degree", "institution", "endYear", "startYear", "year", "grade", "coursework")),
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
    return pages, visible, list(dict.fromkeys(issues))
