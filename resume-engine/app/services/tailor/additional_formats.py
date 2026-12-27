"""Read supported DOCX and plain LaTeX structures without executing active content."""
from io import BytesIO
import re
from zipfile import ZipFile

from docx import Document
from docx.oxml.ns import qn
from docx.table import Table

from .links import valid_destination, with_link_row


def read_docx(data):
    stream = BytesIO(data)
    with ZipFile(stream) as archive:
        entries = archive.infolist()
        if (len(entries) > 1000 or sum(item.file_size for item in entries) > 40 * 1024 * 1024
                or "word/document.xml" not in archive.namelist()
                or "word/vbaProject.bin" in archive.namelist()):
            raise ValueError("Choose a standard DOCX within the decompressed size limit.")
    document = Document(stream)
    lines, warnings = [], []
    seen_headers = set()
    for section in document.sections:
        header = section.header
        if not header.is_linked_to_previous:
            for paragraph in header.paragraphs:
                text = paragraph.text.strip()
                if text and text not in seen_headers:
                    seen_headers.add(text)
                    lines.append(text)
            for table in header.tables:
                for row in table.rows:
                    lines.append(" | ".join(dict.fromkeys(cell.text for cell in row.cells)))
    for block in document.iter_inner_content():
        if isinstance(block, Table):
            for row in block.rows:
                lines.append(" | ".join(dict.fromkeys(cell.text.strip() for cell in row.cells)))
        else:
            text = block.text.strip()
            if text:
                name = block.style.name if block.style else ""
                prefix = "- " if name.startswith("List Bullet") else ""
                suffix = ":" if name.startswith("Heading") and not text.endswith(":") else ""
                lines.append(prefix + text + suffix)
    for box in document.element.xpath(".//w:txbxContent"):
        for paragraph in box.iter(qn("w:p")):
            text = "".join(node.text or "" for node in paragraph.iter(qn("w:t"))).strip()
            if text and text not in lines:
                lines.append(text)
    for section in document.sections:
        for paragraph in section.footer.paragraphs:
            text = paragraph.text.strip()
            if text and not text.isnumeric() and text not in lines:
                lines.append(text)
    return "\n".join(lines), warnings


ARG = r"\s*\{((?:\\.|[^{}\\])*)\}"
SECTION = re.compile(r"\\(?:section|subsection)\*?" + ARG)
FORMATTING = re.compile(r"\\(?:textbf|textit|underline|emph|textnormal|textrm|textsc|texttt)" + ARG)
STRUCTURE = re.compile(r"\\(?:begin|end)\{(?:itemize|enumerate|center)\}(?:\[[^\]\n]*\])?"
                       r"|\\resume(?:SubHeading|Item)List(?:Start|End)\b"
                       r"|\\(?:small|large|Large|huge|Huge|scshape|normalfont|normalsize|footnotesize)\b"
                       r"|\\[vh]space\*?\{[^{}]*\}")
HREF = re.compile(r"\\href" + ARG + ARG)
SUBHEADING = re.compile(r"\\resumeSubheading" + ARG * 4)
PROJECT = re.compile(r"\\resumeProjectHeading" + ARG * 2)
ITEM = re.compile(r"\\resumeItem" + ARG)
PLAIN_ESCAPE = re.compile(r"\\([%#&_{}$])")


def read_latex(source, *, fragment=False):
    """Extract visible resume fields without running uploaded LaTeX or macro definitions."""
    body = re.search(r"\\begin\{document\}(.*?)\\end\{document\}", source, re.S)
    if not body and not fragment:
        raise ValueError("Use a LaTeX document with a plain document body, or provide a PDF or TXT.")
    lines, warnings, links = [], [], []
    text = body.group(1) if body else source
    # Older imports already unescaped percent signs and removed the preamble.
    if not fragment:
        text = re.sub(r"(?<!\\)%[^\r\n]*", "", text)
    text = STRUCTURE.sub("", text)
    for _ in range(12):
        text, count = FORMATTING.subn(r"\1", text)
        if not count:
            break

    def hyperlink(match):
        url = PLAIN_ESCAPE.sub(r"\1", match[1].strip())
        if valid_destination(url):
            links.append(url)
        return match[2]

    def fields(match):
        return "\n" + "\n".join(" ".join(field.split()) for field in match.groups() if field.strip()) + "\n"

    text = HREF.sub(hyperlink, text)
    text = SECTION.sub(lambda m: "\n" + m[1].strip() + ":\n", text)
    text = SUBHEADING.sub(fields, text)
    text = PROJECT.sub(fields, text)
    text = ITEM.sub(lambda m: "\n- " + " ".join(m[1].split()) + "\n", text)
    text = re.sub(r"\\item\b", "\n- ", text)
    text = text.replace(r"\\", "\n").replace("$|$", "|")
    text = re.sub(r"(?<!\\)[{}]", "", text)
    if fragment:
        text = re.sub(r"(?m)^[ \t]*\[leftmargin=[^\]\n]*\]", "", text)
    for number, line in enumerate(text.splitlines(), start=1):
        line = PLAIN_ESCAPE.sub(r"\1", line).strip()
        if not line or line == "-":
            continue
        # LaTeX typesets these as single punctuation glyphs, including in date ranges.
        line = re.sub(r"(?<!\S)---(?=\s)", "\u2014", line)
        line = re.sub(r"(?<=\d)--(?=\d|[A-Z])|(?<!\S)--(?=\s)", "\u2013", line)
        if lines and lines[-1].endswith("|"):
            line = lines.pop() + " " + line
        if re.search(r"\\[A-Za-z]+", line):
            warnings.append(f"LaTeX body line {number}: Unsupported command. Review as text or import a PDF.")
        lines.append(line)
    return with_link_row("\n".join(lines), list(dict.fromkeys(links))), warnings
