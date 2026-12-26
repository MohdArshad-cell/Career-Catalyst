from io import BytesIO
from zipfile import ZipFile

from docx import Document
import pytest

from app.services.tailor.additional_formats import read_docx, read_latex
from app.services.tailor.docx_export import render_docx
from app.services.tailor.ingest import import_file


def test_docx_keeps_headers_and_table_order():
    doc = Document()
    doc.sections[0].header.paragraphs[0].text = "Maya Rao"
    doc.sections[0].header.add_paragraph("maya@example.com")
    doc.add_heading("Experience", level=1)
    table = doc.add_table(rows=1, cols=3)
    for cell, value in zip(table.rows[0].cells, ["Engineer", "Employer", "2020 - 2024"]):
        cell.text = value
    doc.add_paragraph("Reduced latency by 35% using C++.", style="List Bullet")
    stream = BytesIO()
    doc.save(stream)

    imported = import_file("resume.docx", stream.getvalue(), advanced=True)
    assert not imported["warnings"]
    assert imported["resume"]["personal_info"]["email"] == "maya@example.com"
    assert imported["resume"]["experience"][0]["descriptionPoints"] == ["Reduced latency by 35% using C++."]
    reopened = Document(BytesIO(render_docx(imported["resume"])))
    assert "Reduced latency by 35% using C++." in [p.text for p in reopened.paragraphs]


def test_docx_archive_must_be_a_standard_document():
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr("not-a-word-doc.txt", "fixture")
    with pytest.raises(ValueError, match="standard DOCX"):
        read_docx(stream.getvalue())


def test_latex_is_read_as_text_and_unsupported_commands_get_review():
    source = r"""\documentclass{article}
\begin{document}
Maya Rao
\section{Skills}
\begin{itemize}
\item Languages: \textbf{C++, C\#}
\end{itemize}
\unsupported{Additional content}
\end{document}"""
    text, warnings = read_latex(source)
    assert "C++, C#" in text
    assert "Unsupported command" in warnings[0]
    result = import_file("resume.tex", source.encode(), advanced=True)
    assert result["raw_source"] == source
    assert result["warnings"]
