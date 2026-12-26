from app.services.tailor.contracts import SourceFact
from app.services.tailor.matching import match_requirements
from app.services.tailor.requirements import extract_requirements
from app.services.tailor.validation import approved_text


def test_mixed_technology_list():
    requirements = extract_requirements("Required: Java, Maven, Hibernate and JPA")
    assert {item.term for item in requirements} == {"Java", "Maven", "Hibernate", "JPA"}
    assert {item.term for item in extract_requirements("Java, Maven, Hibernate and JPA required.")} == {
        "Java", "Maven", "Hibernate", "JPA"
    }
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


def test_staging_configuration_requires_explicit_controls(monkeypatch):
    from app.services.tailor import staging

    monkeypatch.setattr(staging, "TAILOR_REMOTE_ALLOWED", True)
    monkeypatch.setattr(staging, "TAILOR_ATOMIC_CREDITS_ENABLED", True)
    settings = {
        "TAILOR_APPROVED_DATA_POLICY": "synthetic-only",
        "TAILOR_DEPLOYMENT": "staging",
        "TAILOR_DEDICATED_PROJECT": "true",
        "TAILOR_PROJECT_ID": "synthetic",
        "TAILOR_PROJECT_API_KEY": "synthetic",
        "TAILOR_BUDGET_FRACTION": "0.8",
        "TAILOR_PROJECT_RPM": "10",
        "TAILOR_PROJECT_INPUT_TPM": "20000",
        "TAILOR_PROJECT_RPD": "100",
        "TAILOR_PROJECT_DAILY_TOKENS": "300000",
        "TAILOR_DAILY_SPEND_MICROS": "100000",
        "TAILOR_INPUT_MICROS_PER_MILLION": "100000",
        "TAILOR_OUTPUT_MICROS_PER_MILLION": "400000",
        "TAILOR_USER_RPM": "2",
        "TAILOR_USER_INPUT_TPM": "5000",
        "TAILOR_USER_RPD": "10",
    }
    configured = staging.pilot_settings(settings)
    for invalid in ("disabled", "", "yes", "false", "unknown"):
        assert staging.pilot_settings({**settings, "TAILOR_APPROVED_DATA_POLICY": invalid}) is None
    assert configured is not None
    assert configured.project_limits.rpm == 8
    assert configured.project_limits.daily_tokens == 240000
    assert staging.pilot_settings({**settings, "TAILOR_DEPLOYMENT": "production"}) is None
    assert staging.pilot_settings({**settings, "TAILOR_OUTPUT_MICROS_PER_MILLION": "0"}) is None


def test_staging_controls_checkpoint_before_debit_and_template_replay(monkeypatch):
    import fakeredis
    from contextlib import nullcontext
    from app.services.tailor import staging
    from app.services.tailor.contracts import LocalRequest

    source = "Maya Rao\nmaya@example.com\nExperience\nEngineer | Example Inc | 2020 - 2024\n- Developed REST APIs using Spring Boot."
    request = LocalRequest(resume_text=source, job_description="Spring Boot required.", processing_consent=True)
    budget = staging.Limits(8, 16000, 80, 10000, 100000)
    settings = staging.PilotSettings("synthetic", "synthetic", "synthetic", budget, budget, (10000, 40000),
                                     policy="approved-client-processing")
    redis = fakeredis.FakeRedis()
    monkeypatch.setattr(staging, "pilot_settings", lambda env: settings)
    monkeypatch.setattr(staging, "get_redis_client", lambda: redis)
    monkeypatch.setattr(staging.genai, "Client", lambda **kwargs: nullcontext(object()))
    events, cache, edits = [], {}, []
    job = {"job_id": "synthetic-job", "lease_token": "lease", "status": "claimed"}
    monkeypatch.setattr(staging, "claim", lambda *args: {**job, "status": "ready" if cache else "claimed"})
    def transit(database, owner, claim, action, verified=None):
        events.append(action)
        if action == "verified_ready":
            cache.update(verified)
        return {"hold": "held", "dispatch": "dispatched", "verified_ready": "ready"}[action]
    monkeypatch.setattr(staging, "transition", transit)
    def rpc(database, name, **args):
        if name == "checkpoint_tailor_edits":
            events.append("checkpoint")
            edits.extend(args["p_edits"])
            return True
        if name == "get_tailor_result":
            return cache
        return {"edits": edits, "state": "ready", "lease_token": "lease"}
    monkeypatch.setattr(staging, "rpc", rpc)
    def rewrite(**args):
        assert args["before_dispatch"]()
        events.append("provider")
        fact = next(fact for fact in args["facts"] if fact.kind == "bullet")
        assert args["persist_edits"]([{"id": fact.id, "text": "Built REST APIs using Spring Boot."}])
        return {"status": "verified", "mode": "ai_verified", "pdf_base64": "first"}
    monkeypatch.setattr(staging, "rewrite_preview", rewrite)
    monkeypatch.setattr(staging, "render_verified_preview", lambda *args: {
        "status": "verified", "mode": "ai_verified", "pdf_base64": "rerendered",
    })
    assert staging.run_tailoring_request(request, None, "owner")["charged_credits"] == 3
    assert staging.run_tailoring_request(request, None, "owner")["charged_credits"] == 0
    replay = staging.run_tailoring_request(request.model_copy(update={"template_name": "classic"}), None, "owner")
    assert replay["charged_credits"] == 0 and replay["pdf_base64"] == "rerendered"
    assert events == ["hold", "dispatch", "provider", "checkpoint", "verified_ready"]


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
