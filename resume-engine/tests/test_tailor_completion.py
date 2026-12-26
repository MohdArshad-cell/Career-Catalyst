from app.services.tailor.contracts import SourceFact
from app.services.tailor.matching import match_requirements
from app.services.tailor.requirements import extract_requirements
from app.services.tailor.validation import approved_text


def test_mixed_technology_list():
    requirements = extract_requirements("Required: Java, Maven, Hibernate and JPA")
    assert {item.term for item in requirements} == {"Java", "Maven", "Hibernate", "JPA"}
    facts = [SourceFact(id="a", source_path="skills", kind="skill", text="JavaScript, Hibernate, JPA")]
    matches = {match.requirement.term: match.status for match in match_requirements(requirements, facts)}
    assert matches == {"Java": "absent", "Maven": "absent", "Hibernate": "explicit", "JPA": "explicit"}


def test_evidence_cues_preserve_affirmative_clauses():
    requirements = extract_requirements(
        "Required: Machine Learning, Deep Learning, Reinforcement Learning, AWS and Kubernetes"
    )
    facts = [SourceFact(id="a", source_path="skills", kind="skill",
                       text="Machine Learning, Deep Learning, Reinforcement Learning; currently learning AWS; no experience with Kubernetes")]
    matches = {match.requirement.term: match.status for match in match_requirements(requirements, facts)}
    assert matches == {"machine learning": "explicit", "Deep Learning": "explicit",
                       "Reinforcement Learning": "explicit", "AWS": "partial", "Kubernetes": "absent"}


def test_paraphrase_preserves_metrics_tools_and_ownership():
    assert approved_text("Developed REST APIs using Spring Boot.", "Built REST APIs using Spring Boot.")
    assert not approved_text("Improved latency by 35%.", "Improved latency by -35%.")
    assert not approved_text("Saved $3 million.", "Saved $3 billion.")
    assert not approved_text("Improved conversion by 3 percentage points.", "Improved conversion by 3%.")
    assert not approved_text("Supported development of REST APIs.", "Led development of REST APIs.")
    assert not approved_text("Built REST APIs using Spring Boot.", "Built REST APIs using Hibernate.")


def test_rollback_respects_each_local_only_alias(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main

    monkeypatch.setattr(main, "TAILOR_V2_ENABLED", False)
    monkeypatch.setattr(main, "verify_user_only", lambda credentials: {"user_id": "owner"})
    def forbid(*args, **kwargs):
        raise AssertionError("Local-only requests cannot reach legacy tailoring.")
    monkeypatch.setattr(main, "verify_user_and_tokens", forbid)
    monkeypatch.setattr(main, "execute_tailor_chain", forbid)
    monkeypatch.setattr(main, "deduct_token_and_log", forbid)
    client = TestClient(main.app)
    for intent in ({"local_only": True}, {"localOnly": True}, {"local_only": False, "localOnly": True}):
        reply = client.post("/api/ai/tailor", json={
            "resumeText": "Synthetic profile", "jobDescription": "Python required", **intent,
        }, headers={"Authorization": "Bearer synthetic"})
        assert reply.status_code == 503
        assert "No AI processing was started." in reply.json()["detail"]
