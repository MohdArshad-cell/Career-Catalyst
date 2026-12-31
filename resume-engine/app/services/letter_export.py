"""Produce all formats from the same reviewed text, never from client-supplied TeX."""
from base64 import b64encode
from contextlib import contextmanager
from datetime import date
from io import BytesIO
from threading import BoundedSemaphore
import json
import unicodedata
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
from .tailor.links import valid_destination, web_target
from .tailor.text_profile import EMAIL

LETTER_COMPILERS = BoundedSemaphore(1)


@contextmanager
def export_metrics(operation):
    """Report a failed document even when HTTP returns a recoverable draft."""
    class FailedDocument(Exception):
        pass

    try:
        with telemetry.baseline(operation) as stats:
            yield
            if stats.values["export_failed"] or stats.fields.get("ai_outcome") == "export_failed":
                raise FailedDocument
    except FailedDocument:
        # The metrics scope recorded failure. Leave the draft response intact.
        pass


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


def canonical(value):
    # Keep case, units and punctuation. Preserve line ends until we can tell
    # a discretionary break from a hyphen that was in the approved text.
    value = unicodedata.normalize("NFKC", value).translate(str.maketrans({
        "‘": "'", "’": "'", "“": '"', "”": '"', "‐": "-", "‑": "-", "\u00ad": None,
    }))
    return "\n".join(" ".join(line.split()) for line in value.splitlines() if line.strip())


def verify_text(text, data):
    actual = canonical(text)
    if "\ufffd" in actual:
        raise PreviewError("missing_glyph")
    fields = [("name", data["name"])]
    fields.extend(("contact", c["label"]) for c in data["contacts"])
    fields.append(("date", data["date"]))
    start = len(fields)
    items = data["paragraphs"]
    for n, line in enumerate(items):
        category = {0: "salutation", 1: "opening", len(items)-3: "closing",
                    len(items)-2: "sign_off", len(items)-1: "signature"}.get(n, "body")
        fields.append((category, line))

    def mismatch(index):
        diagnostics(mismatch_field=fields[index][0], mismatch_paragraph_index=max(0, index-start+1))
        raise PreviewError("text_mismatch")

    pos = 0
    for index, (field, value) in enumerate(fields):
        if field == "contact" and index > 1:
            separator = re.match(r"\s*[|¦•·]?\s*", actual[pos:])
            pos += separator.end()
        else:
            while pos < len(actual) and actual[pos].isspace():
                pos += 1
        expected = canonical(value).replace("\n", " ")
        for j, char in enumerate(expected):
            if j and char != " ":
                if actual.startswith("-\n", pos) and char.isalpha() and expected[j-1].isalpha():
                    pos += 2
                elif actual.startswith("\n", pos) and (field == "contact" or expected[j-1] == "-"):
                    pos += 1
            if pos == len(actual) or (actual[pos] != char and not (char == " " and actual[pos] == "\n")):
                mismatch(index)
            pos += 1
    if actual[pos:].strip():
        mismatch(len(fields)-1)


def link_key(uri):
    # Decode only unreserved characters. Escaped /, #, & and ? can change a destination.
    def escape(match):
        value = chr(int(match[1], 16))
        return value if value.isascii() and (value.isalnum() or value in "-._~") else match[0].upper()

    return re.sub(r"%([0-9a-fA-F]{2})", escape, uri)


def verify_links(page, data):
    expected = [link_key(item["url"]) for item in data["contacts"] if item["url"]]
    actual = []
    for link in sorted(page.get_links(), key=lambda item: (round(item["from"].y0), item["from"].x0)):
        uri = link.get("uri")
        if not valid_destination(uri):
            raise PreviewError("link_mismatch")
        key = link_key(uri)
        # A wrapped email may have a separate annotation on each line.
        if actual and actual[-1] == key and key.startswith("mailto:"):
            continue
        actual.append(key)
    if actual != expected:
        raise PreviewError("link_mismatch")


ERRORS = {
    "compiler_unavailable": "The PDF compiler is unavailable.",
    "compiler_busy": "The PDF compiler is busy.",
    "compiler_timeout": "PDF compilation timed out.",
    "compilation_failed": "The letter could not be compiled.",
    "cache_incomplete": "The PDF compiler is missing a required package.",
    "font_unavailable": "A required PDF font is unavailable.",
    "missing_glyph": "A character is unavailable in the PDF font. Check unusual symbols or emoji.",
    "invalid_pdf": "The exported PDF could not be opened.",
    "too_long": "This letter exceeds one page. Shorten the letter or contact details.",
    "overflow": "Text extends beyond the page. Shorten very long unbroken words or contact details.",
    "text_mismatch": "The PDF text did not match the approved letter.",
    "link_mismatch": "The PDF contact links did not match your contact details.",
}


def diagnostics(**fields):
    for key, value in fields.items():
        telemetry.label(key, value)


def verify(pdf, data):
    diagnostics(export_stage="open_pdf")
    try:
        document = pymupdf.open(stream=pdf, filetype="pdf")
    except (ValueError, RuntimeError):
        raise PreviewError("invalid_pdf") from None
    with document:
        if document.needs_pass:
            raise PreviewError("invalid_pdf")
        diagnostics(pdf_page_count=len(document), export_stage="layout")
        if not len(document) or document.is_repaired:
            raise PreviewError("invalid_pdf")
        if len(document) != 1:
            raise PreviewError("too_long")
        page = document[0]
        if any(x < -1 or y < -1 or right > page.rect.width + 1 or bottom > page.rect.height + 1
               for x, y, right, bottom, *_ in page.get_text("words", clip=pymupdf.INFINITE_RECT())):
            raise PreviewError("overflow")
        diagnostics(export_stage="text", text_verification_status="failed")
        verify_text(page.get_text(), data)
        diagnostics(text_verification_status="passed", export_stage="links", link_verification_status="failed")
        verify_links(page, data)
        diagnostics(link_verification_status="passed")


def render(data):
    diagnostics(export_stage="compile", compiler_status="running", pdf_page_count=0,
                text_verification_status="not_run", link_verification_status="not_run")
    try:
        source, pdf = ResumeGenerator().render_preview("letter_editor", data)
    except PreviewError as error:
        diagnostics(compiler_status=error.code)
        raise
    except OSError:
        diagnostics(compiler_status="compiler_unavailable")
        raise PreviewError("compiler_unavailable") from None
    diagnostics(compiler_status="ok")
    telemetry.timed("verification", verify, pdf, data)
    telemetry.count("verified_exports")
    return dict(pdf_base64=b64encode(pdf).decode(), latex_code=source)


def export(header, text):
    data = dict(**header, paragraphs=paragraphs(text), spacing=10)
    diagnostics(export_stage="docx", export_error_code="none", compiler_status="not_run",
                pdf_page_count=0, text_verification_status="not_run", link_verification_status="not_run",
                overflow_detected=False, missing_glyph_detected=False, compiler_timeout=False)
    for counter in ("compile_ms", "verification_ms", "export_attempts"):
        telemetry.count(counter, 0)
    result = {}
    try:
        result["docx_base64"] = telemetry.timed("docx", word_export, data)
        diagnostics(docx_status="verified")
    except Exception:
        telemetry.count("docx_export_failed")
        diagnostics(docx_status="docx_export_failed")
        result["docx_error"] = "Word export failed. You can still copy the complete letter."
    try:
        diagnostics(export_stage="queue")
        if not LETTER_COMPILERS.acquire(timeout=2):
            raise PreviewError("compiler_busy")
        try:
            for spacing in (10, 5):
                data["spacing"] = spacing
                telemetry.count("export_attempts")
                try:
                    result.update(render(data))
                    break
                except PreviewError as error:
                    if error.code not in {"too_long", "overflow"}:
                        raise
                    diagnostics(overflow_detected=True)
                    if spacing == 5:
                        raise
        finally:
            LETTER_COMPILERS.release()
    except Exception as error:
        code = error.code if isinstance(error, PreviewError) else "invalid_pdf"
        if code not in ERRORS:
            code = "compilation_failed"
        diagnostics(export_error_code=code, missing_glyph_detected=code == "missing_glyph",
                    compiler_timeout=code == "compiler_timeout")
        telemetry.count("export_failed")
        result["export_error"] = ERRORS[code] + " Your text is preserved. Retry the PDF for free."
        result["export_error_code"] = code
    else:
        diagnostics(export_stage="complete", export_error_code="docx_export_failed" if "docx_error" in result else "none")
    return result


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
    result = export(header, request.text)
    return dict(**result, charged_credits=0, status="export_failed" if result.get("export_error") else "user_reviewed")
