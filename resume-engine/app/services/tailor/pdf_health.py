"""Synthetic compiler and font probe, runnable offline at image build and deployment."""
import sys
import pymupdf

from app.generator import ResumeGenerator
from .export_checks import check_pdf
from .layout import CAPACITY


def fixture(size, template):
    entries = []
    # Denser templates need more entries to exercise the second and third page.
    entries_per_size = {"classic": (2, 6, 15), "base_template": (2, 6, 15),
                        "modern_line": (2, 5, 11), "elegant": (2, 9, 15), "professional": (2, 9, 15)}
    for index in range(entries_per_size.get(template, (2, 6, 13))[size - 1]):
        year = 2024 - 2 * index
        entries.append({
            "company": f"Example Systems {index + 1}", "role": "Platform Engineer",
            "startDate": f"Jan {year - 1}", "endDate": f"Dec {year}",
            "descriptionPoints": [
                f"Reduced response times by {15 + index}% using PostgreSQL indexing and execution plan analysis.",
                f"Saved ${25 + index},000 in annual licensing costs by consolidating redundant reporting services.",
                "Maintained C++ and C# integrations for reconciliation, exception tracking and audit reporting.",
                "Designed REST APIs for finance teams and documented access controls for monthly account reviews.",
            ] + ([
                "Tested recovery procedures with technical support and documented incident response decisions.",
                "Automated release validation for internal payment systems using Python and versioned datasets.",
            ] if size > 1 else []),
        })
    return {
        "personal_info": {"fullName": "Ren\u00e9e Garc\u00eda", "email": "candidate@example.org",
                          "phone": "+91 98765 43210" if size != 2 else "+1 202 555 0142",
                          "github": "https://github.com/example"},
        "summary": "Platform engineer focused on reliable reporting systems and payment reconciliation. "
                   "Reviewed \u20b91,200, \u00a350 and \u20ac300 in fees.",
        "experience": entries,
        "projects": [{"name": name, "descriptionPoints": [text]} for name, text in (
            ("Audit Viewer", "Built a searchable audit trail for monthly reporting using Python."),
            ("Ledger Tools", "Designed a SQL reconciliation report for outstanding balances."))],
        "skills": [{"name": "Languages", "value": "Python, C++, C#, SQL"}],
        "custom_sections": [{"heading": "Publications", "items": [{"title": "Practical Reporting Systems"}]}],
    }


def probe(template, size=1, prewarm=False):
    resume = fixture(size, template)
    _, pdf = ResumeGenerator().render_preview(template, resume, prewarm=prewarm)
    pages, _, issues = check_pdf(pdf, resume)
    if issues:
        raise RuntimeError((template, size, issues))
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        if not all(page.get_fonts() for page in document):
            raise RuntimeError("Missing PDF fonts")
        if not any("github.com/example" in link.get("uri", "") for page in document for link in page.get_links()):
            raise RuntimeError("Missing link")
    return pages


if __name__ == "__main__":
    for name in CAPACITY:
        for size in ([1, 2, 3] if "--release" in sys.argv else [1]):
            pages = probe(name, size, "--prewarm" in sys.argv)
            print(name, size, pages, flush=True)
            if size != pages:
                raise RuntimeError(f"{name} expected {size} pages and rendered {pages}")
