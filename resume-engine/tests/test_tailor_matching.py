import pytest

from app.services.tailor.contracts import LocalRequest
from app.services.tailor.ingest import import_text
from app.services.tailor.local import run_local_tailor
from app.services.tailor.matching import match_requirements
from app.services.tailor.planner import rewrite_candidates
from app.services.tailor.requirements import extract_requirements

PROFILE = """Maya Rao
maya@example.com

Experience
Engineer | Example Industries | Jan 2020 - Dec 2024
- Maintained project documentation.
- Built Spring Boot REST APIs backed by PostgreSQL and reduced latency by 35%.
- Evaluated AWS and decided against adoption.

Skills
Languages: JavaScript, C++, C#, .NET, and SQL
Tools: Render, PostgreSQL

Publications
- Practical Systems Design, 2024
"""


def analyze(jd, source=PROFILE):
    imported = import_text(source)
    assert imported["warnings"] == []
    return {m.requirement.term: m for m in match_requirements(
        extract_requirements(jd), imported["facts"]
    )}


def test_similar_terms_alternatives_and_negation():
    matches = analyze("Requirements:\nJava, AWS, C++, C#, .NET, PostgreSQL or MySQL.\nKafka not required.")
    assert matches["Java"].status == "absent"
    assert matches["C++"].status == matches["C#"].status == matches[".NET"].status == "explicit"
    assert matches["AWS"].status == "uncertain"
    assert matches["PostgreSQL or MySQL"].status == "explicit"
    assert "Kafka" not in matches
    assert analyze("AWS required", PROFILE.replace("AWS", "hosting"))["AWS"].status == "absent"


def test_credentials_and_task_context_are_separate():
    matches = analyze("Build REST APIs. Manage Kubernetes. Current clinical license required. 5 years of Java required.")
    assert matches["REST APIs"].status == "explicit"
    assert matches["Kubernetes"].status == "absent"
    assert matches["Current clinical license required."].requirement.priority == "eligibility"
    assert matches["5 years of Java required."].status == "uncertain"
    assert analyze("Migrate PostgreSQL.")["PostgreSQL"].status == "partial"


@pytest.mark.parametrize("term,alias", [
    ("RFIs", "Requests for Information"), ("finite element analysis", "FEA"),
    ("electronic health records", "EHR"), ("financial modeling", "financial modelling"),
    ("A/B testing", "split testing"),
])
def test_aliases_across_domains(term, alias):
    source = PROFILE + f"\nSkills\nMethods: {alias}\n"
    assert analyze(term + " required", source)[term].status == "equivalent"


def test_dynamic_candidate_budget():
    imported = import_text(PROFILE)
    facts = imported["facts"]
    matches = list(analyze("Build REST APIs using PostgreSQL.").values())
    assert len(rewrite_candidates(matches, facts, 1000, 250)) == 1
    assert rewrite_candidates(matches, facts, 0, 250) == []
    assert rewrite_candidates(matches, facts, 1000, 50) == []


def test_preview_prioritizes_without_adding_facts(monkeypatch):
    from app.services.tailor.local import ResumeGenerator
    from app.services.llm_client import genai

    monkeypatch.setattr(genai.Client, "__init__", lambda *a, **k: pytest.fail("Unexpected provider call"))

    def render(self, template, resume):
        bullets = resume["experience"][0]["descriptionPoints"]
        assert "reduced latency by 35%" in bullets[0]
        assert len(bullets) == 3
        assert resume["custom_sections"][0]["heading"] == "Publications"
        import pymupdf
        with pymupdf.open() as doc:
            doc.new_page().insert_text((40, 40), bullets[0], fontsize=8)
            return "LaTeX preview", doc.tobytes()

    monkeypatch.setattr(ResumeGenerator, "render_preview", render)
    monkeypatch.setattr("app.services.tailor.local.check_pdf", lambda pdf, approved: (
        1, approved["experience"][0]["descriptionPoints"][0].casefold(), []
    ))
    request = LocalRequest(resumeText=PROFILE, jobDescription="PostgreSQL required. Kafka preferred.")
    result = run_local_tailor(request, None, "user")
    assert result.mode == "local" and result.charged_credits == 0
    assert result.report.visible_after == 1 and result.report.supported_by_profile == 1
    assert result.changes and result.pdf_base64


def test_unclear_employer_never_renders(monkeypatch):
    from app.services.tailor.local import ResumeGenerator
    monkeypatch.setattr(ResumeGenerator, "render_preview", lambda *a: pytest.fail("Rendered ambiguous data"))
    request = LocalRequest(resumeText="Experience\nExample Corp\n- Developed using C++",
                           jobDescription="C++ required")
    assert run_local_tailor(request, None, "user").mode == "review_required"
