import pytest
import shutil


@pytest.mark.skipif(not shutil.which("tectonic"), reason="This check requires cached Tectonic templates")
@pytest.mark.parametrize("template", ["base_template", "classic", "elegant", "modern_line", "one_column", "professional"])
def test_export_verifies_either_header_order(template):
    from app.generator import ResumeGenerator
    from app.services.tailor.export_checks import check_pdf

    approved = {
        "personal_info": {"fullName": "Synthetic Candidate", "email": "fixture@example.com",
                          "linkedin": "https://www.linkedin.com/in/sample/",
                          "github": "https://github.com/sample",
                          "portfolio_url": "https://example.com/site_a?ref=one&title=a%20b#about"},
        "experience": [{"role": "Engineer", "company": "Example Employer", "startDate": "2021",
                        "endDate": "2024", "descriptionPoints": ["Reduced response time by 35%."]}],
        "projects": [{"name": "Example Project", "descriptionPoints": ["Built REST APIs using Java."]}],
    }
    _, pdf = ResumeGenerator().render_preview(template, approved)
    assert check_pdf(pdf, approved)[2] == []
    approved["personal_info"]["github"] = "https://github.com/another"
    assert "link is missing or changed" in check_pdf(pdf, approved)[2][0]


def test_export_cannot_take_credit_from_a_project_for_an_employer():
    import pymupdf
    from app.services.tailor.export_checks import check_pdf

    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((20, 40), "Experience\nEmployer Example\nEngineer\nProjects\nPersonal Project\nReduced errors by 35%.")
        pdf = document.tobytes()
    _, _, issues = check_pdf(pdf, {
        "experience": [{"role": "Engineer", "company": "Employer Example",
                        "descriptionPoints": ["Reduced errors by 35%."]}],
        "projects": [{"name": "Personal Project", "descriptionPoints": ["Reduced errors by 35%."]}],
    })
    assert issues == ["Experience entry 1: An approved bullet is missing or changed."]


@pytest.mark.skipif(not shutil.which("tectonic"), reason="This check requires cached Tectonic templates")
def test_wrapped_project_text_has_the_same_type_as_the_rest_of_the_bullet():
    import pymupdf
    from app.generator import ResumeGenerator
    from app.services.tailor.ingest import import_text

    resume = import_text("Sample Candidate\nProjects\nBooking | Redis, Python\n"
                         "- Built a queue using Redis\nDistributed Locks to prevent duplicates.\n"
                         "- Reduced repeated reads by\n80% using caching.")["resume"]
    tex, pdf = ResumeGenerator().render_preview("classic", resume)
    assert r"\textbf{Booking}" in tex
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        spans = [span for block in document[0].get_text("dict")["blocks"]
                 for line in block.get("lines", []) for span in line["spans"]]
        styles = []
        for word in ("Built", "Distributed", "Reduced", "80%"):
            rect = document[0].search_for(word)[0]
            span = next(s for s in spans if pymupdf.Rect(s["bbox"]).contains(rect.tl + (1, 1)))
            styles.append((span["font"], span["size"]))
        assert len(set(styles)) == 1 and "Bold" not in styles[0][0]
