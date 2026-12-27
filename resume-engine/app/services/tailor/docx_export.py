"""Render an approved profile to DOCX and reopen the result to check text."""
from io import BytesIO

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE as RT

from .links import destinations, valid_destination


def render_docx(resume):
    document = Document()
    approved = []

    def paragraph(text, style=None):
        if text:
            document.add_paragraph(text, style=style)
            approved.append(text)

    def entry(item, fields):
        paragraph(" | ".join(item[field] for field in fields if item.get(field)))
        for text in item.get("descriptionPoints") or []:
            paragraph(text, "List Bullet")

    def hyperlink(uri):
        text = uri.removeprefix("mailto:")
        if not valid_destination(uri):
            paragraph(text)
            return
        row = document.add_paragraph()
        link = OxmlElement("w:hyperlink")
        link.set(qn("r:id"), row.part.relate_to(uri, RT.HYPERLINK, is_external=True))
        run = row.add_run(text)
        run.underline = True
        link.append(run._r)
        row._p.append(link)
        approved.append(text)

    contact = resume.get("personal_info") or {}
    paragraph(contact.get("fullName") or contact.get("name"), "Title")
    for key in ("phone", "address"):
        paragraph(contact.get(key))
    for uri in destinations(resume):
        hyperlink(uri)
    if resume.get("summary"):
        paragraph("Summary", "Heading 1")
        paragraph(resume["summary"])

    for title, section, fields in (
        ("Experience", "experience", ("role", "company", "location", "startDate", "endDate")),
        ("Projects", "projects", ("name", "tech_stack", "startDate", "endDate")),
        ("Skills", "skills", ("name", "value")),
        ("Education", "education", ("degree", "institution", "location", "year",
                                     "startYear", "endYear", "grade", "coursework")),
        ("Certifications", "certifications", ("name", "issuer", "date")),
        ("Achievements", "achievements", ("description",)),
    ):
        if resume.get(section):
            paragraph(title, "Heading 1")
            for item in resume[section]:
                entry(item, fields)

    for section in resume.get("custom_sections") or []:
        paragraph(section["heading"], "Heading 1")
        for item in section["items"]:
            entry(item, ("title", "subtitle", "date"))

    for section in resume.get("source_sections") or []:
        paragraph(section["heading"], "Heading 1")
        for line in section["lines"]:
            paragraph(line)

    stream = BytesIO()
    document.save(stream)
    stream.seek(0)
    reopened = Document(stream)
    if [item.text for item in reopened.paragraphs] != approved:
        raise ValueError("The DOCX export changed or lost approved text.")
    return stream.getvalue()
