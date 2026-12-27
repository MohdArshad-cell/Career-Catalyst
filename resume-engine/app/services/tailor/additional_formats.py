"""Read supported DOCX and plain LaTeX structures without executing active content."""
from io import BytesIO
import re
from zipfile import ZipFile

from docx import Document
from docx.oxml.ns import qn
from docx.table import Table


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


SECTION = re.compile(r"\\(?:section|subsection)\*?\{([^{}]+)\}")
FORMATTING = re.compile(r"\\(?:textbf|textit|underline|emph)\{([^{}]*)\}")
STRUCTURE = re.compile(r"\\(?:begin|end)\{(?:document|itemize|enumerate|center)\}")
PLAIN_ESCAPE = re.compile(r"\\([%#&_{}$])")


def read_latex(source):
    body = re.search(r"\\begin\{document\}(.*?)\\end\{document\}", source, re.S)
    if not body:
        raise ValueError("Use a LaTeX document with a plain document body, or provide a PDF or TXT.")
    lines, warnings = [], []
    for number, line in enumerate(body.group(1).splitlines(), start=1):
        line = re.split(r"(?<!\\)%", line, maxsplit=1)[0]
        line = SECTION.sub(lambda match: match.group(1) + ":", line)
        line = STRUCTURE.sub("", line)
        line = re.sub(r"\\item\b", "- ", line)
        while FORMATTING.search(line):
            line = FORMATTING.sub(r"\1", line)
        line = PLAIN_ESCAPE.sub(r"\1", line.replace(r"\\", "\n"))
        if re.search(r"\\[A-Za-z]+", line):
            warnings.append(f"LaTeX body line {number}: Unsupported command. Review as text or import a PDF.")
        if line.strip():
            lines.append(line.strip())
    return "\n".join(lines), warnings
