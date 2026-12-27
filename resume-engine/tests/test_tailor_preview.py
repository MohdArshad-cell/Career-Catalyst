import pytest
import shutil


@pytest.mark.skipif(not shutil.which("tectonic"), reason="This check requires cached Tectonic templates")
@pytest.mark.parametrize("template", ["base_template", "classic", "elegant", "modern_line", "one_column", "professional"])
def test_export_verifies_either_header_order(template):
    from app.generator import ResumeGenerator
    from app.services.tailor.export_checks import check_pdf

    approved = {
        "personal_info": {"fullName": "Synthetic Candidate", "email": "fixture@example.com"},
        "experience": [{"role": "Engineer", "company": "Example Employer", "startDate": "2021",
                        "endDate": "2024", "descriptionPoints": ["Reduced response time by 35%."]}],
        "projects": [{"name": "Example Project", "descriptionPoints": ["Built REST APIs using Java."]}],
    }
    _, pdf = ResumeGenerator().render_preview(template, approved)
    assert check_pdf(pdf, approved)[2] == []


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
