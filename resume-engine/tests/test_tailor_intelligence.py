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
