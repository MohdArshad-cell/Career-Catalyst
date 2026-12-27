import base64

import pytest
import pymupdf
from pydantic import ValidationError

from app.services.tailor.contracts import TailorRequest
from app.services.tailor.ingest import import_file


MULTILINE_RESUME = """Example Candidate
+91-9000000000 | fixture@example.org | LinkedIn | GitHub | Portfolio
Summary
Backend engineer developing production services.
Education
Example Institute of Technology
Lucknow, India
Bachelor of Technology in Information Technology (GPA: 7.87/10.0)
Sep 2022 – May 2026
Relevant Coursework: Databases, Computer Networks.
Technical Skills
Languages: Java, Python
Experience
Software Engineer (Part-time / Prev. Intern)
Mar 2025 – Present
Example Startup
Remote
• Built REST services and reduced request latency
by 40% using Python.
• Maintained deployment automation for the platform.
Research & Publications
Service Reliability Study
Nov 2025 – Present
• Analyzed database latency using
repeatable load tests.
"""


def test_multiline_resume_tailor_endpoint_returns_verified_pdf(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main

    def unexpected(*args, **kwargs):
        pytest.fail("Local tailoring must not use Gemini or deduct credits")

    monkeypatch.setitem(main.app.dependency_overrides, main.verify_user_only, lambda: {"user_id": "synthetic"})
    monkeypatch.setattr(main, "deduct_token_and_log", unexpected)
    payload = {"resume_text": MULTILINE_RESUME, "template_name": "one_column",
               "job_description": "## Required Technical Skills\nPython\n"
                                  "**You don't need to know every technology listed above.**\n"
                                  "Interested candidates can apply through LinkedIn.",
               "local_only": True}
    response = TestClient(main.app).post("/api/ai/tailor", json=payload,
                                        headers={"Authorization": "Bearer synthetic"})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["mode"] == "local", result["warnings"]
    assert any("Missing URLs" in message for message in result["warnings"])
    assert result["charged_credits"] == 0
    assert result["report"]["pdf_text_check"] == "passed"
    with pymupdf.open(stream=base64.b64decode(result["pdf_base64"]), filetype="pdf") as document:
        text = " ".join(" ".join(page.get_text().split()) for page in document)
    assert "Example Startup" in text and "by 40% using Python" in text
    assert "Example Institute of Technology" in text and "repeatable load tests" in text
    assert "Lucknow, India" in text


def test_multiline_facts_keep_source_offsets_and_metrics():
    imported = import_file("resume.txt", MULTILINE_RESUME.encode("utf-8"))
    assert imported["warnings"] == []
    for fact in imported["facts"]:
        assert MULTILINE_RESUME[fact.start:fact.end] == fact.text
    bullet = next(fact for fact in imported["facts"] if fact.kind == "bullet")
    assert bullet.text_value == "Built REST services and reduced request latency by 40% using Python."
    assert bullet.metrics == ["40%"]


def test_old_aliases_and_conflicting_sources():
    assert TailorRequest(resumeText="Resume", jobDescription="JD").resume_text == "Resume"
    with pytest.raises(ValidationError):
        TailorRequest(resumeText="Text", resumeId="ff3040a0-9841-41c9-8a52-a191db26a136", jobDescription="JD")
    with pytest.raises(ValidationError):
        TailorRequest(resumeText="Text", jobDescription=" ")


def test_source_paths_and_unmapped_sections_are_retained():
    data = b'{"skills":[{"name":"C++"}],"licenses":["Example license"]}'
    imported = import_file("resume.json", data)
    assert imported["source"]["licenses"] == ["Example license"]
    assert [fact.source_path for fact in imported["facts"]] == ["/skills/0/name"]
    assert any("/licenses" in warning for warning in imported["warnings"])


def test_lines_round_trip_and_ambiguity_is_flagged():
    imported = import_file("resume.txt", b"Example Employer\nReduced latency 35%")
    for fact in imported["facts"]:
        assert imported["source"][fact.start:fact.end] == fact.text
    assert imported["warnings"]


def test_pdf_page_coordinates_and_scan_warning():
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((40, 50), "Example Employer")
        pdf.new_page()
        imported = import_file("resume.pdf", pdf.tobytes())
    assert imported["blocks"][0]["page"] == 1
    assert len(imported["blocks"][0]["box"]) == 4
    assert any("Page 2" in warning for warning in imported["warnings"])


def test_project_wrapping_keeps_acronyms_numbers_and_proper_names_in_bullets():
    from app.services.tailor.ingest import import_text
    data = import_text("""Example Person
Projects
Store | Python, Redis
- Prevented double booking using
Distributed Locks with Redis.
- Removed
80% of duplicate requests.
- Handled payments with
Stripe webhooks and a queue.
Second Project
- Tracked errors
Third Project
- Built a website.""")
    first, second, third = data["resume"]["projects"]
    assert first == {"name": "Store", "tech_stack": "Python, Redis", "descriptionPoints": [
        "Prevented double booking using Distributed Locks with Redis.",
        "Removed 80% of duplicate requests.", "Handled payments with Stripe webhooks and a queue."]}
    assert second["name"] == "Second Project" and third["name"] == "Third Project"
    assert all(fact.kind != "project" for fact in data["facts"] if fact.text.startswith("80%"))


def test_pdf_destinations_survive_upload_text_vault_and_word_without_remote_disclosure():
    from io import BytesIO
    from docx import Document
    from app.services.tailor.docx_export import render_docx
    from app.services.tailor.generation import prepare
    from app.services.tailor.ingest import import_text

    urls = ["mailto:sam@example.org", "https://www.linkedin.com/in/sample/",
            "https://github.com/sample", "https://work.example.org/?a=b&x=1#work",
            "https://github.com/sample/project"]
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((40, 40), "Sam Hill\nsam@example.org | LinkedIn | GitHub | Portfolio\nSummary\nEngineer")
        for i, uri in enumerate(urls + [urls[1], "javascript:invalid", "file:///invalid"]):
            page.insert_link({"kind": pymupdf.LINK_URI, "uri": uri,
                              "from": pymupdf.Rect(40+i*40, 43, 78+i*40, 54)})
        source = import_file("cv.pdf", pdf.tobytes())["source"]
    assert "javascript:" not in source and "file:" not in source
    assert source.count(urls[1]) == 1
    imported = import_text(source)
    assert not imported["warnings"]
    assert not imported["resume"].get("missing_link_labels")
    for warnings in ([], ["Use raw lines"]):
        resume, _, prompt = prepare({**imported, "warnings": warnings}, "Engineer")
        assert all(uri not in str(prompt) for uri in urls)
        assert resume["personal_info"]["github"] == urls[2]
        assert resume["extra_links"] == [urls[4]]
        doc = Document(BytesIO(render_docx(resume)))
        assert {link.url for row in doc.paragraphs for link in row.hyperlinks} == set(urls)


@pytest.mark.parametrize("name,data", [
    ("resume.json", b"{}"), ("resume.json", b"broken"),
    ("resume.pdf", b"wrong type"), ("resume.txt", b"binary\x00data"),
])
def test_invalid_import(name, data):
    with pytest.raises(ValueError):
        import_file(name, data)



def test_import_api_requires_authentication(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main

    client = TestClient(main.app)
    files = {"file": ("resume.txt", b"Example Employer", "text/plain")}
    assert client.post("/api/tailor/import", files=files).status_code in (401, 403)
    monkeypatch.setitem(main.app.dependency_overrides, main.verify_user_only,
                        lambda: {"user_id": "synthetic"})
    result = client.post("/api/tailor/import", files=files)
    assert result.status_code == 200
    assert result.json()["source"] == "Example Employer"


def test_bounded_pdf_import_worker_returns_block_coordinates():
    from app.services.tailor.import_worker import extract_pdf

    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((40, 50), "Example Employer")
        result = extract_pdf(pdf.tobytes())
    assert result["blocks"][0]["page"] == 1
    assert result["facts"][0]["text"] == "Example Employer"


def test_overlapping_roles_do_not_double_count_employment():
    from datetime import date
    from app.services.tailor.dates import known_employment_months

    assert known_employment_months([
        {"startDate": "Jan 2021", "endDate": "Dec 2021"},
        {"startDate": "Jun 2021", "endDate": "Feb 2022"},
        {"startDate": "2020", "endDate": "present"},
    ], date(2023, 1, 1)) == 14
