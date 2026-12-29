"""Produce all formats from the same reviewed text, never from client-supplied TeX."""
from base64 import b64encode
from datetime import date
from io import BytesIO
from threading import BoundedSemaphore
import json
import re

from cryptography.fernet import InvalidToken
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.shared import Pt, Inches
from fastapi import HTTPException
from pydantic import BaseModel, Field
import pymupdf

from app.generator import PreviewError, ResumeGenerator
from .review_results import codec
from .tailor import telemetry
from .tailor.export_checks import normalize
from .tailor.links import pdf_destinations, valid_destination, web_target
from .tailor.text_profile import EMAIL

LETTER_COMPILERS = BoundedSemaphore(1)


class LetterRevision(BaseModel):
    ticket: str = Field(min_length=80, max_length=32768)
    text: str = Field(min_length=10, max_length=6000)
    reviewed: bool = False


def letter_header(contact):
    name = (contact.get("fullName") or contact.get("name") or "").strip()
    if not name or len(name) > 110 or EMAIL.search(name) or "\n" in name:
        raise HTTPException(422, "Check your name in the resume header before continuing.")
    items = []
    email = contact.get("email") or ""
    if EMAIL.fullmatch(email):
        items.append(dict(label=email, url="mailto:" + email))
    for key in ("phone", "address"):
        if value := contact.get(key):
            items.append(dict(label=value.strip(), url=""))
    for key, label in (("linkedin", "LinkedIn"), ("github", "GitHub"), ("portfolio_url", "Portfolio")):
        value = (contact.get(key) or "").strip()
        if value and "." in value:
            url = web_target(value)
            if valid_destination(url):
                items.append(dict(label=label, url=url))
    if sum(len(c["label"]) + len(c["url"]) for c in items) > 7800:
        raise HTTPException(422, "Shorten the contact fields before exporting.")
    return dict(name=name, contacts=items, date=date.today().strftime("%B %d, %Y"))


def paragraphs(text):
    return [" ".join(line.split()) for line in text.splitlines() if line.strip()]


def word_export(data):
    doc = Document()
    section = doc.sections[0]
    section.top_margin = section.bottom_margin = Inches(.7)
    section.left_margin = section.right_margin = Inches(.85)
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)
    style.paragraph_format.space_after = Pt(data["spacing"])
    heading = doc.add_paragraph().add_run(data["name"])
    heading.bold, heading.font.size = True, Pt(18)
    approved = [data["name"]]
    if data["contacts"]:
        row = doc.add_paragraph()
        for index, item in enumerate(data["contacts"]):
            if index:
                row.add_run(" | ")
            run = row.add_run(item["label"])
            if item["url"]:
                target = OxmlElement("w:hyperlink")
                target.set(qn("r:id"), row.part.relate_to(item["url"], RT.HYPERLINK, is_external=True))
                run.underline = True
                target.append(run._r)
                row._p.append(target)
        approved.append(" | ".join(c["label"] for c in data["contacts"]))
    for line in [data["date"], *data["paragraphs"]]:
        doc.add_paragraph(line)
        approved.append(line)
    stream = BytesIO()
    doc.save(stream)
    stream.seek(0)
    reopened = Document(stream)
    links = [h.url for row in reopened.paragraphs for h in row.hyperlinks]
    if ([row.text for row in reopened.paragraphs] != approved or
            links != [item["url"] for item in data["contacts"] if item["url"]]):
        raise ValueError("Word verification failed")
    return b64encode(stream.getvalue()).decode()


def render(data):
    source, pdf = ResumeGenerator().render_preview("letter_editor", data)
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        if len(document) != 1:
            raise PreviewError("too_long")
        page = document[0]
        if any(x < -1 or y < -1 or right > page.rect.width + 1 or bottom > page.rect.height + 1
               for x, y, right, bottom, *_ in page.get_text("words")):
            raise PreviewError("overflow")
        actual = normalize(page.get_text())
        expected = [data["name"], *(c["label"] for c in data["contacts"]), data["date"], *data["paragraphs"]]
        for item in expected:
            before, found, actual = actual.partition(normalize(item))
            if not found or before.strip(" \n|"):
                raise PreviewError("text_mismatch")
        if actual.strip() or set(pdf_destinations(document)) != {i["url"] for i in data["contacts"] if i["url"]}:
            raise PreviewError("link_mismatch")
    telemetry.count("verified_exports")
    result = dict(pdf_base64=b64encode(pdf).decode(), latex_code=source)
    try:
        result["docx_base64"] = word_export(data)
    except Exception:
        telemetry.count("docx_unavailable")
    return result


def export(header, text):
    data = dict(**header, paragraphs=paragraphs(text), spacing=10)
    if not LETTER_COMPILERS.acquire(timeout=2):
        telemetry.count("export_busy")
        return dict(export_error="The letter compiler is busy. Your text is ready. Retry for free in a moment.")
    try:
        try:
            return render(data)
        except PreviewError as error:
            if error.code != "too_long":
                raise
            data["spacing"] = 5
            return render(data)
    except (PreviewError, ValueError, RuntimeError) as error:
        telemetry.count("export_failed")
        long = getattr(error, "code", "") in {"too_long", "overflow"}
        return dict(export_error="Shorten the letter or contact fields to fit one page." if long else
                    "The PDF could not be verified. Check special characters and links, then retry for free.")
    finally:
        LETTER_COMPILERS.release()


def attach_ticket(result, owner):
    # Issue a fresh owner-bound ticket even on replay. Keep its plaintext out of logs.
    header = json.dumps(result["header"], ensure_ascii=False).encode()
    result["ticket"] = codec("letter-export:" + owner).encrypt(header).decode()
    return result


def revise(request, owner):
    try:
        header = json.loads(codec("letter-export:" + owner).decrypt(request.ticket, ttl=3600))
    except InvalidToken:
        raise HTTPException(409, "This editing session expired. Copy your edits before reopening the letter.") from None
    if not request.reviewed or not paragraphs(request.text) or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", request.text):
        raise HTTPException(422, "Review the text and confirm your edits before exporting.")
    return dict(**export(header, request.text), charged_credits=0, status="user_reviewed")
