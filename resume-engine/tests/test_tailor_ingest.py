import pytest
import pymupdf
from pydantic import ValidationError

from app.services.tailor.contracts import LocalRequest
from app.services.tailor.ingest import import_file


def test_old_aliases_and_conflicting_sources():
    assert LocalRequest(resumeText="Resume", jobDescription="JD").resume_text == "Resume"
    with pytest.raises(ValidationError):
        LocalRequest(resumeText="Text", selectionMode="auto", jobDescription="JD")
    with pytest.raises(ValidationError):
        LocalRequest(resumeText="Text", jobDescription=" ")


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


@pytest.mark.parametrize("name,data", [
    ("resume.json", b"{}"), ("resume.json", b"broken"),
    ("resume.pdf", b"wrong type"), ("resume.txt", b"binary\x00data"),
])
def test_invalid_import(name, data):
    with pytest.raises(ValueError):
        import_file(name, data)



def test_import_api_requires_flag_and_authentication(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main

    client = TestClient(main.app)
    files = {"file": ("resume.txt", b"Example Employer", "text/plain")}
    assert client.post("/api/tailor/import", files=files).status_code in (401, 403)
    monkeypatch.setitem(main.app.dependency_overrides, main.verify_user_only,
                        lambda: {"user_id": "synthetic"})
    monkeypatch.setattr(main, "TAILOR_V2_ENABLED", False)
    assert client.post("/api/tailor/import", files=files).status_code == 404
    monkeypatch.setattr(main, "TAILOR_V2_ENABLED", True)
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
