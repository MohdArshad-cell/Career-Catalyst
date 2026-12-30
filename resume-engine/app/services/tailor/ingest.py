"""Transient local import. Preserve source material and surface uncertain mappings."""
import json
import re
import subprocess
from zipfile import BadZipFile

import pymupdf
from pydantic import AliasChoices, BaseModel, ValidationError
from app.models import ResumeData
from .contracts import SourceFact
from .text_profile import parse_text, separate_campus, unwrap_text
from .links import normalize_legacy_links, pdf_destinations, with_link_row

MAX_BYTES = 10 * 1024 * 1024
MAX_TEXT = 200_000
PARSER_VERSION = "14"


METRIC = re.compile(r"(?<!\w)(?:[$€£₹]\s*)?\d[\d,.]*(?:\s?(?:%|ms\b|hours?\b|days?\b|users?\b|[KM]\b))?", re.I)
VERB = re.compile(r"^\s*(\w+)")


def _json_facts(parsed, source):
    facts, warnings = [], []

    def visit(value, raw, path, canonical, parent=None):
        if isinstance(value, BaseModel):
            observed = set()
            for name in type(value).model_fields:
                if name not in value.model_fields_set:
                    continue
                alias = type(value).model_fields[name].validation_alias
                keys = alias.choices if isinstance(alias, AliasChoices) else [name]
                key = next(key for key in keys if key in raw)
                observed.add(key)
                child_path = path + "/" + key
                field = getattr(value, name)
                visit(field, raw[key], child_path, canonical + "/" + name, parent)
            warnings.extend(f"{path}/{key}: Confirm how to preserve this unmapped field."
                            for key in raw.keys() - observed)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                child_path = path + "/" + str(index)
                visit(child, raw[index], child_path, canonical + "/" + str(index),
                      "item." + canonical.strip("/").replace("/", ".") + "." + str(index)
                      if isinstance(child, BaseModel) else parent)
        elif isinstance(value, str) and value.strip():
            parts = canonical.split("/")
            section = parts[1]
            kind = "unclassified"
            if section == "personal_info":
                kind = "contact"
            elif section == "skills" and parts[-1] == "value":
                kind = "skill"
            elif section == "experience" and parts[-1] == "role":
                kind = "role"
            elif section == "summary":
                kind = "summary"
            elif "descriptionPoints" in parts:
                kind = "custom" if section == "custom_sections" else "bullet"
            elif section == "projects" and parts[-1] == "tech_stack":
                kind = "practice"
            elif section in {"certifications", "education"}:
                kind = "credential"
            facts.append(SourceFact(id=f"fact.{len(facts)}", text=raw,
                                    parent_id=parent, source_path=path, resume_path=canonical, kind=kind))

    visit(parsed, source, "", "")
    return facts, warnings


def unmapped_json(source):
    if not any(isinstance(value, str) and value.strip() for value in flatten(source)):
        raise ValueError("The resume contains no readable facts.")
    return {"parser_version": PARSER_VERSION, "source": source, "resume": {},
            "facts": [], "warnings": ["Use original JSON fields."]}


def flatten(value):
    if isinstance(value, dict):
        value = value.values()
    elif not isinstance(value, list):
        yield value
        return
    for child in value:
        yield from flatten(child)


def import_text(text):
    if not text.strip() or len(text) > MAX_TEXT:
        raise ValueError("Provide nonblank resume text within 200,000 characters.")
    document = "\\begin{document}" in text
    if document or re.search(r"(?m)^[ \t]*\\resume(?:Subheading|ProjectHeading|Item)\b", text):
        from .additional_formats import read_latex
        text, _ = read_latex(text, fragment=not document)
    if not text.strip():
        raise ValueError("The resume contains no readable text.")
    if text.lstrip().startswith(("{", "[")):
        try:
            source = json.loads(text)
            if not isinstance(source, (dict, list)) or not source:
                raise ValueError
            parsed = ResumeData.model_validate(source)
            facts, warnings = _json_facts(parsed, source)
        except ValidationError:
            return unmapped_json(source)
        except (ValueError, RecursionError):
            raise ValueError("The resume JSON could not be mapped. Check field types and structure.") from None
        if not facts:
            return unmapped_json(source)
        resume = parsed.model_dump()
        for index, role in enumerate(parsed.experience or []):
            if not all((role.company, role.role, role.startDate, role.endDate)):
                warnings.append(f"/experience/{index}: Confirm employer, title, start and end dates.")
        for index, section in enumerate(resume.get("custom_sections") or []):
            for item_index, item in enumerate(section["items"]):
                if not item["title"]:
                    warnings.append(f"/custom_sections/{index}/items/{item_index}: Confirm the custom entry title.")
        personal = resume.get("personal_info")
        if personal and not personal["fullName"]:
            personal["fullName"] = personal["name"]
    else:
        source = unwrap_text(normalize_legacy_links(text))
        facts = [SourceFact(id=f"line.{index}", text=line.group(), source_path="text",
                            start=line.start(), end=line.end())
                 for index, line in enumerate(re.finditer(r"[^\r\n]+", source)) if line.group().strip()]
        resume, warnings = parse_text(facts)

    for item in resume.get("education") or []:
        separate_campus(item)
    for fact in facts:
        if fact.kind in {"bullet", "practice", "custom"}:
            phrase = fact.text_value or fact.text
            fact.metrics = [match.group().rstrip(".,") for match in METRIC.finditer(phrase)]
            verb = VERB.match(phrase)
            fact.ownership_verb = verb.group(1) if verb else None
    return {"parser_version": PARSER_VERSION, "source": source, "resume": resume,
            "facts": facts, "warnings": warnings}


def reading_order(items, width):
    """Read each column top to bottom between full-width headings."""
    midpoint = width / 2
    left = [item for item in items if item[2] < midpoint]
    right = [item for item in items if item[0] > midpoint]
    if not any(l[1] < r[3] and r[1] < l[3] for l in left for r in right):
        return items, False
    # Isolated right-aligned dates belong to the preceding row.
    if min(len(left), len(right)) < 2 or not any(len(i[4].split()) >= 6 for i in right):
        return items, True
    result, columns = [], []
    for block in items:
        if block[0] <= midpoint <= block[2]:
            result.extend(sorted(columns, key=lambda b: (b[0] > midpoint, b[1])))
            columns = []
            result.append(block)
        else:
            columns.append(block)
    result.extend(sorted(columns, key=lambda b: (b[0] > midpoint, b[1])))
    return result, True


def import_file(filename, data, *, advanced=False, ocr=False):
    if not data or len(data) > MAX_BYTES:
        raise ValueError("Choose a nonempty file up to 10 MB.")
    extension = filename.lower().rsplit(".", 1)[-1]
    if extension in {"txt", "json"}:
        if b"\x00" in data:
            raise ValueError("The upload contains binary data.")
        text = data.decode("utf-8-sig")
        if extension == "json" and not text.lstrip().startswith(("{", "[")):
            raise ValueError("A JSON resume must be an object or list.")
        return import_text(text)
    if advanced and extension in {"docx", "tex", "latex"}:
        from .additional_formats import read_docx, read_latex
        try:
            raw_source = None if extension == "docx" else data.decode("utf-8-sig")
            text, warnings = read_docx(data) if extension == "docx" else read_latex(raw_source)
        except (BadZipFile, KeyError, RuntimeError):
            raise ValueError("The document is unreadable. Provide a PDF or plain text.") from None
        imported = import_text(text)
        imported["warnings"].extend(warnings)
        if raw_source is not None:
            imported["raw_source"] = raw_source
        return imported
    if extension != "pdf" or not data.startswith(b"%PDF-"):
        raise ValueError("Choose a supported resume file.")
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        if doc.needs_pass or not 1 <= len(doc) <= 20:
            raise ValueError("Choose an unlocked PDF with 1 to 20 pages.")
        blocks, warnings = [], []
        length = 0
        for page in doc:
            items = [block for block in page.get_text("blocks", sort=True) if block[6] == 0]
            if len(items) > 2000 or page.rect.width * page.rect.height > 4_000_000:
                raise ValueError("This PDF page exceeds the supported processing limits.")
            items, parallel = reading_order(items, page.rect.width)
            if parallel:
                warnings.append(f"Page {page.number + 1}: Confirm the reading order of parallel columns.")
            if not items and ocr:
                try:
                    pixmap = page.get_pixmap(dpi=140, colorspace=pymupdf.csGRAY)
                    recognized = subprocess.run(
                        ["tesseract", "stdin", "stdout", "-l", "eng"], input=pixmap.tobytes("png"),
                        capture_output=True, check=True, timeout=7,
                    ).stdout.decode("utf-8")
                    if recognized.strip():
                        warnings.append(f"Page {page.number + 1}: Confirm OCR names, numbers and dates.")
                        items = [(0, 0, page.rect.width, page.rect.height, recognized, 0, 0)]
                except (OSError, subprocess.SubprocessError, UnicodeError):
                    warnings.append(f"Page {page.number + 1}: OCR was unavailable.")
            if not items:
                warnings.append(f"Page {page.number + 1} needs OCR or pasted text.")
            for x0, y0, x1, y1, content, *_ in items:
                length += len(content)
                if length > MAX_TEXT:
                    raise ValueError("Extracted text exceeds 200,000 characters.")
                blocks.append({"page": page.number + 1, "box": [x0, y0, x1, y1], "text": content})
        repeated = set()
        visible_blocks = []
        previous = None
        for block in blocks:
            page = doc[block["page"] - 1]
            _, top, _, bottom = block["box"]
            text_key = block["text"].strip()
            marginal = top < page.rect.height * 0.08 or bottom > page.rect.height * 0.94
            marker = (text_key, top < page.rect.height * 0.08)
            ignored = marginal and marker in repeated
            if marginal:
                repeated.add(marker)
            block["repeated_header_or_footer"] = ignored
            if not ignored:
                # Preserve real paragraph gaps at the same or an outer indent.
                # A trailing newline in a PDF block alone is not a blank line.
                if (previous and previous["page"] == block["page"]
                        and top - previous["box"][3] > 5
                        and block["box"][0] <= previous["box"][0] + 1):
                    visible_blocks.append("")
                visible_blocks.append(block["text"].rstrip("\r\n"))
                previous = block
        text = "\n".join(visible_blocks)
        # The UI and Vault store only "source". Preserve URI annotations even
        # when the visible PDF contains just "LinkedIn" or a project label.
        text = with_link_row(text, pdf_destinations(doc))
        result = import_text(text) if text.strip() else {
            "parser_version": PARSER_VERSION, "source": "", "facts": [], "warnings": []}
        result["page_count"] = len(doc)
        result["blocks"] = blocks
        result["warnings"].extend(warnings)
        return result
