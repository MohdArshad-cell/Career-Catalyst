import pytest

from app.services.tailor.contracts import SourceFact
from app.services.tailor.rewrite import Patch
from app.services.tailor.validation import approved_text, verify_patch, verdict


@pytest.mark.parametrize("proposal", [
    "Built REST APIs with Spring Boot.", "Using Spring Boot, built REST APIs.",
    "REST APIs were built by me using Spring Boot.", "Created RESTful APIs via Spring Boot.",
])
def test_semantic_restructuring(proposal):
    assert approved_text("Developed REST APIs using Spring Boot.", proposal)


@pytest.mark.parametrize("proposal", [
    "Led development of REST APIs.", "Built REST APIs using Go.",
    "Developed REST APIs with Spring Boot in 2024.", "Built REST APIs with Spring Boot, reducing costs.",
    "Built REST APIs with Spring Boot for 10 users.", "Built REST APIs without Spring Boot.",
])
def test_unverified_claims(proposal):
    assert not approved_text("Developed REST APIs using Spring Boot.", proposal)


def test_metric_attachment_and_review():
    assert verdict(["Reduced costs by 10% and reduced latency by 20%."],
                   "Reduced latency by 10% and reduced costs by 20%.") == "rejected"
    assert verdict(["Built internal REST APIs."], "Built REST APIs.") == "uncertain"
    assert not approved_text("The team built REST APIs.", "Built REST APIs.")
    assert not approved_text("Built services to reduce latency.", "Built services, reducing latency.")


def evidence():
    return [SourceFact(id=f"b{i}", parent_id="role", source_path="", kind="bullet", text=text)
            for i, text in enumerate([
                "Developed REST APIs for the internal payment reconciliation platform using Spring Boot.",
                "Reduced response time by 35% using PostgreSQL indexing and execution plan analysis.",
                "Automated daily international account reconciliation checks for the finance operations team using Python and SQL.",
            ])]


def test_multisource_summary_and_parent_scope():
    facts = evidence()
    first = facts[0].text.replace("Developed", "Built")[:-1] + " and reduced" + facts[1].text[7:]
    patch = Patch.model_validate({
        "bullets": [{"id": "b0", "parent_id": "role", "evidence_ids": ["b0", "b1"], "text": first}],
        "summary": {"text": first + " " + facts[2].text, "evidence_ids": ["b0", "b1", "b2"],
                    "sentence_evidence": [["b0", "b1"], ["b2"]]},
    })
    ids = {"b0", "b1", "b2"}
    accepted, restored = verify_patch(patch, facts, ids)
    assert set(accepted) == {"summary", "b0"} and not restored
    facts[1].parent_id = "other"
    assert not verify_patch(patch, facts, ids)[0]
    facts[1].parent_id = "role"
    patch.summary.text = patch.summary.text.replace("35%", "45%")
    assert "summary" not in verify_patch(patch, facts, ids)[0]


def test_scoped_duration_and_context():
    from app.services.tailor.ingest import import_text
    from app.services.tailor.matching import match_requirements
    from app.services.tailor.requirements import extract_requirements

    profile = import_text("""Sam Example
Experience
Java Developer | Studio | Jan 2020 - Dec 2022
- Built Java applications using Spring Boot.
- Improved PostgreSQL query response times through indexing and execution plan analysis.
Java Engineer | Second | Jan 2022 - Dec 2023
- Reviewed Java applications.
Certifications
PMP certification""")
    def match(jd):
        return match_requirements(extract_requirements(jd), profile["facts"], profile["resume"]["experience"])
    mixed = match("Must have 3 years of Java and Spring Boot experience.")
    assert [item.status for item in mixed] == ["explicit", "explicit", "uncertain"]
    assert mixed[-1].requirement.duration_scope == [["Java"], ["Spring Boot"]]
    assert mixed[-1].verified_months == 0
    ranged = match("Preferred: 3-5 years of Java or Kotlin experience.")[-1]
    assert ranged.requirement.maximum_months == 60 and ranged.requirement.priority == "preferred"
    assert ranged.status == "explicit" and ranged.verified_months == 48
    assert match("Mandatory PMP certification.")[0].status == "explicit"
    task = match("Optimize database performance and reduce query execution time.")[0]
    assert task.status == "partial" and "indexing" in task.source_text


def test_writing_profiles_and_skills():
    from app.services.tailor.writing import PROFILES, optimize_skills, guidance
    from app.services.tailor.contracts import EvidenceReport
    assert len(PROFILES) == 19 and all(len(v) == 8 for v in PROFILES.values())
    style = guidance(EvidenceReport(requirements=[], required_total=0, supported_by_profile=0,
                                    job_title="Mechanical Engineer"))
    assert "FEA" in style and "Salesforce" not in style
    rows = [{"name": "Skills", "value": "Postgres, Java, PostgreSQL, K8s"}]
    assert [r["value"] for r in optimize_skills(rows, [])] == ["PostgreSQL", "Java", "Kubernetes"]
    rows[0]["value"] = "Learning Java, AWS"
    assert optimize_skills(rows, []) == rows


def test_policy_consent_and_trusted_pair():
    from app.services.tailor.staging import permits_processing, SYNTHETIC_PAIR
    from app.services.tailor.contracts import LocalRequest
    request = LocalRequest(resume_text=SYNTHETIC_PAIR[0], job_description=SYNTHETIC_PAIR[1],
                           processing_consent=True)
    for policy in ("disabled", "unknown", "", None):
        assert not permits_processing(policy, request)
    assert permits_processing("synthetic-only", request)
    request.job_description += " secret"
    assert not permits_processing("synthetic-only", request)
    assert permits_processing("approved-client-processing", request)
    request.processing_consent = False
    assert not permits_processing("approved-client-processing", request)


@pytest.mark.parametrize("mode", ["one_page", "two_page", "extended_cv", "preserve"])
def test_layout_preflight_and_redaction(mode):
    import json
    from app.services.tailor.staging import SYNTHETIC_PAIR
    from app.services.tailor.contracts import LocalRequest
    from app.services.tailor.local import analyze_tailor
    from app.services.tailor.orchestrator import prepare_rewrite
    text = SYNTHETIC_PAIR[0] + " Contact Synthetic Candidate at test@fixture.example or +91 9876543210."
    request = LocalRequest(resume_text=text, job_description=SYNTHETIC_PAIR[1], layout_mode=mode)
    _, profile, facts, report, _ = analyze_tailor(request, None, "owner")
    request_data = prepare_rewrite(profile["resume"], facts, report, "classic", mode, 2)
    data = json.loads(request_data.contents)
    assert data["space"]["mode"] == mode and data["space"]["original_pages"] == 2
    for secret in ["Synthetic Candidate", "test@fixture", "9876543210", "Fixture Labs"]:
        assert secret not in request_data.contents


def test_overflow_is_bounded_and_unbillable(monkeypatch):
    from app.services.tailor import orchestrator
    calls = []
    def render(self, template, approved, compact=False):
        calls.append(compact)
        return "tex", b"pdf"
    monkeypatch.setattr(orchestrator.ResumeGenerator, "render_preview", render)
    monkeypatch.setattr(orchestrator, "check_pdf", lambda *args: (2, "", []))
    result = orchestrator.render_verified_preview({}, None, "classic", [], {}, "one_page")
    assert result["status"] == "layout_review" and calls == [False, True]
    assert "pdf_base64" not in result


def test_split_multiple_durations_and_noun_phrase():
    from app.services.tailor.requirements import extract_requirements
    from app.services.tailor.matching import match_requirements
    items = extract_requirements("Five years in banking and 2 years of management required.")
    durations = [item for item in items if item.category == "seniority"]
    assert [item.minimum_months for item in durations] == [60, 24]
    assert [item.duration_scope for item in durations] == [[["banking"]], [["management"]]]
    assert all(item.priority == "required" for item in items)
    facts = [SourceFact(id="f", kind="skill", source_path="", text="peer review")]
    assert match_requirements(extract_requirements("Peer review required."), facts)[0].status == "explicit"

    methods = match_requirements(extract_requirements("Experimental design, peer review and MATLAB required."), facts)
    assert next(m.status for m in methods if m.requirement.term == "peer review") == "explicit"

def test_contribution_scope():
    source = "Worked on REST APIs using Spring Boot."
    assert approved_text(source, "Contributed to REST API development using Spring Boot.")
    for bad in ("Led REST API development using Spring Boot.", "Built REST APIs using Spring Boot.",
                "Contributed to REST API development using Kafka.", "Managed REST API development."):
        assert not approved_text(source, bad)

def test_tool_first_requires_an_existing_completed_action():
    assert approved_text("Automated testing using Python.", "Used Python to automate testing.")
    assert not approved_text("Automated testing using Python.", "Used Python to automate deployments.")
    assert not approved_text("Automated testing using Python.", "Used Go to automate testing.")
    assert not approved_text("Used Python to automate testing.", "Automated testing using Python.")

def test_explicit_jd_acronym_is_not_lost():
    from app.services.tailor.writing import optimize_skills
    from app.services.tailor.requirements import extract_requirements
    from app.services.tailor.matching import match_requirements
    facts = [SourceFact(id="s", kind="skill", source_path="", text="PCB, AutoCAD")]
    matches = match_requirements(extract_requirements("PCB required."),facts)
    rows = optimize_skills([{"name":"Tools","value":"AutoCAD, PCB, printed circuit boards"}],matches)
    assert rows == [{"name":"Tools","value":"PCB, AutoCAD"}]
