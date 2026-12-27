"""Exercise the public endpoint with an offline Gemini transport and real PDF compilation."""
import base64
import json
from types import SimpleNamespace
from uuid import uuid4

import fakeredis
import httpx
import pytest
from fastapi.testclient import TestClient
from google.genai import types

from app import main
from app.services.tailor import generation, service
from app.services.tailor.ingest import import_text
from app.services.tailor.validation import safe_edit, safe_summary
from test_tailor_ingest import MULTILINE_RESUME


class Jobs:
    def __init__(self):
        self.by_key = {}
        self.events = []
        self.logs = []

    def table(self, name):
        assert name == "generation_logs"
        return SimpleNamespace(insert=lambda row: SimpleNamespace(execute=lambda: self.logs.append(row)))

    def rpc(self, name, params):
        def result(value):
            return SimpleNamespace(execute=lambda: SimpleNamespace(data=value))

        owner = params["p_owner"]
        if name in {"claim_resume_generation", "find_tailor_job"}:
            key = owner, params["p_content_key"]
            if key not in self.by_key:
                if name == "find_tailor_job":
                    return result(None)
                self.by_key[key] = {"job_id": str(uuid4()), "lease_token": "lease", "status": "claimed"}
            return result(self.by_key[key].copy())
        job = next(v for (user, _), v in self.by_key.items() if user == owner and v["job_id"] == params["p_job"])
        if name == "transition_tailor_job":
            action = params["p_action"]
            self.events.append(action)
            if action == "verified_ready":
                job["result"] = params["p_verified_result"]
                assert job["result"]["pdf_base64"] and job["result"]["report"]["pdf_text_check"] == "passed"
            job["status"] = {"hold":"held", "dispatch":"dispatched", "verified_ready":"ready", "fail":"failed"}[action]
            return result(job["status"])
        if name == "checkpoint_tailor_edits":
            self.events.append("checkpoint")
            job["edits"] = params["p_edits"]
            return result(True)
        if name == "get_tailor_result":
            return result(job.get("result"))
        assert name == "tailor_render_checkpoint"
        return result({"state": job["status"], "edits": job["edits"], "lease_token": "lease"})


@pytest.fixture
def app(monkeypatch):
    db, redis = Jobs(), fakeredis.FakeRedis()
    monkeypatch.setattr(main, "supabase", db)
    monkeypatch.setattr(main, "redis_client", redis)
    monkeypatch.setattr(service, "get_redis_client", lambda: redis)
    monkeypatch.setattr(service, "TAILOR_REMOTE_ALLOWED", True)
    monkeypatch.setattr(service, "TAILOR_ATOMIC_CREDITS_ENABLED", True)
    state = SimpleNamespace(owner="one", db=db, calls=[], status=200,
                            proposal={"summary": "Backend engineer building services using Python.",
                                      "edits": [{"id":0, "text":"Reduced request latency by 40% by building REST services using Python."},
                                                {"id":1, "text":"Led 25 engineers deploying Kubernetes."}],
                                      "skills":[{"name":"Languages","skills":["Python","Kubernetes"]}]})
    monkeypatch.setitem(main.app.dependency_overrides, main.verify_user_only, lambda: {"user_id": state.owner})
    client = generation.genai.Client

    def respond(request):
        payload = json.loads(request.content)
        state.calls.append(json.loads(payload["contents"][0]["parts"][0]["text"]))
        if state.status == "timeout":
            raise httpx.ReadTimeout("private", request=request)
        if state.status != 200:
            return httpx.Response(state.status, json={"error":{"code":state.status,"message":"private"}})
        return httpx.Response(200, json={
            "candidates":[{"content":{"role":"model","parts":[{"text":json.dumps(state.proposal)}]},
                           "finishReason":"STOP"}],
            "usageMetadata":{"promptTokenCount":420,"candidatesTokenCount":140,"thoughtsTokenCount":4}
        })

    def fake_client(**kwargs):
        return client(api_key="fixture", http_options=types.HttpOptions(
            client_args={"transport":httpx.MockTransport(respond)}))

    monkeypatch.setattr(generation.genai,"Client",fake_client)
    state.client = TestClient(main.app)
    state.submit = lambda **extra: state.client.post("/api/ai/tailor", json={
        "resumeText":MULTILINE_RESUME, "jobDescription":"Python engineer", "processingConsent":True,
        "templateName":"one_column", **extra})
    return state


def test_one_call_cache_and_replay(app):
    first = app.submit()
    assert first.status_code == 200, first.text
    result = first.json()
    assert result["charged_credits"] == 3
    assert "Reduced request latency" in result["latex_code"]
    assert "Maintained deployment" in result["latex_code"]
    assert "Kubernetes" not in result["latex_code"]
    assert app.submit().json()["charged_credits"] == 0
    assert app.submit(templateName="classic", job_id=result["job_id"]).json()["pdf_base64"]
    word = app.submit(export_format="docx", job_id=result["job_id"]).json()
    assert base64.b64decode(word["docx_base64"]).startswith(b"PK")
    manual = app.client.post("/api/ai/compile-only", json={"latex_code":result["latex_code"], "export_docx":True})
    assert base64.b64decode(manual.json()["docx_base64"]).startswith(b"PK")
    assert app.db.events == ["hold","dispatch","checkpoint","verified_ready"]
    assert [row["tokens_deducted"] for row in app.db.logs] == [3]
    assert len(app.calls) == 1
    assert "fixture@example.org" not in str(app.calls) and "Example Candidate" not in str(app.calls)
    app.owner = "another"
    assert app.submit(job_id=result["job_id"]).status_code == 409
    assert app.submit().status_code == 200
    assert app.submit(jobDescription="Python engineer with different scope").status_code == 200
    assert len(app.calls) == 3


@pytest.mark.parametrize("status,expected", [(429,429), (503,503), (200,502), ("timeout",504)])
def test_failure_no_retry_or_charge(app, status, expected):
    app.status, app.proposal = status, {"bad": "response"}
    response = app.submit()
    assert response.status_code == expected, response.text
    assert len(app.calls) == 1 and app.db.events == ["hold","dispatch","fail"]
    assert "private" not in response.text


def test_failed_request_history_is_not_a_credit_deduction(app, monkeypatch):
    def unavailable(*args):
        raise RuntimeError("private")
    monkeypatch.setattr(service, "generate", unavailable)
    assert app.submit().status_code == 503
    assert [row["tokens_deducted"] for row in app.db.logs] == [0]
    assert "private" not in str(app.db.logs)


def test_consent_and_quota(app, monkeypatch):
    assert app.submit(processingConsent=False).status_code == 422
    local = app.submit(localOnly=True, local_only=False)
    assert local.status_code == 200, local.text
    assert local.json()["mode"] == "local"
    monkeypatch.setenv("TAILOR_RPM", "0")
    assert app.submit().status_code == 503
    assert not app.calls and "verified_ready" not in app.db.events


def test_unfamiliar_resume_uses_same_call(app):
    app.proposal = {"summary":"Operations analyst supporting intake.", "headings":[0], "edits":[]}
    response = app.submit(resumeText="Sample Person\nname@example.org\nCommunity service\nOperations analyst\nManaged clinic intake.")
    assert response.status_code == 200, response.text
    assert "Community service" in response.json()["latex_code"]
    assert "Managed clinic intake" in response.json()["latex_code"]
    assert "name@example.org" not in str(app.calls)
    assert len(app.calls) == 1


def test_employer_first_and_json():
    resume = import_text("Sam Hill\nExperience\nExample Corp\nBusiness Analyst\n2022 - 2024\n- Prepared reports.")
    assert resume["resume"]["experience"][0]["company"] == "Example Corp"
    assert resume["resume"]["experience"][0]["role"] == "Business Analyst"
    custom = import_text('{"work":[{"hospital":"Example Clinic","position":"Nurse"}]}')
    assert "Example Clinic" in str(custom["source"]) and custom["warnings"]


def test_paraphrasing_and_attribution():
    source = "Worked on Spring Boot APIs with the backend team and reduced response time by 35% using PostgreSQL indexing."
    edit = "Reduced API response times by 35% through PostgreSQL indexing, collaborating with the backend engineering team to optimize Spring Boot services."
    assert safe_edit(source, edit)
    assert not safe_edit(source, edit.replace("35%", "50%"))
    assert not safe_edit(source, edit.replace("team", "team using Redis"))
    assert not safe_edit("Assisted team with scheduling.", "Led team scheduling.")
    assert not safe_summary(source, "Senior developer with 10 years of experience.")


@pytest.mark.parametrize("rewrite,accepted", [
    ("Increased API latency by 35% using Redis.", False),
    ("Reduced API costs by 35% using Redis.", False),
    ("Reduced API latency by -35% using Redis.", False),
    ("Reduced API latency by 35 ms using Redis.", False),
    ("Reduced API latency to 35% using Redis.", False),
    ("Cut API latency by 35% using Redis.", True),
    ("Using Redis, lowered API response times by 35 percent.", True),
    ("Delivered a 35% reduction in API latency using Redis.", True),
])
def test_contextual_metrics(rewrite, accepted):
    source = "Reduced API latency by 35% using Redis."
    assert safe_edit(source, rewrite) is accepted
    assert safe_summary(source, rewrite) is accepted


def test_metrics_stay_with_their_outcomes_and_owners():
    source = "Reduced costs by 15% and increased revenue by 25%."
    assert safe_edit(source, "Grew revenue by 25% and cut costs by 15%.")
    assert not safe_edit(source, "Reduced costs by 25% and increased revenue by 15%.")
    assert not safe_edit("Cut latency from 80 ms to 60 ms.", "Cut latency from 60 ms to 80 ms.")
    assert not safe_edit("Supported 100+ users.", "Supported 100 users.")
    assert not safe_edit("Led testing at Acme.", "Performed testing at Acme.")
    assert not safe_edit("Built services for Acme.", "Built services for Delta.")
    assert not safe_edit("Built services for Project Atlas.", "Built services.")
    assert safe_edit("Developed REST APIs using Spring Boot.", "Built REST APIs with Spring Boot.")


def test_bad_outcome_only_restores_affected_bullet():
    points = ["Reduced API latency by 35% using Redis.", "Developed REST APIs using Spring Boot."]
    proposal = generation.Proposal(summary="", edits=[
        {"id": 0, "text": "Reduced API costs by 35% using Redis."},
        {"id": 1, "text": "Built REST APIs with Spring Boot."},
    ])
    result = generation.apply_proposal({"experience": [{"descriptionPoints": points}]},
                                       points, {"edit_limit": 2}, proposal)
    assert result["warnings"]
    assert result["resume"]["experience"][0]["descriptionPoints"] == [proposal.edits[1].text, points[0]]


def test_keep_technical_details_and_group_qualified_skills_once():
    assert not safe_edit("Monitored p99 latency via Micrometer and Grafana.",
                         "Monitored latency using Grafana.")
    assert not safe_edit("Integrated OpenTelemetry with Zipkin.", "Integrated tracing with Zipkin.")
    assert not safe_edit("Used HikariCP connection pooling.", "Used connection pooling.")
    skills = [{"name": "Backend", "value": "Spring Boot 3, Redis (Caching/Locks), PostgreSQL"},
              {"name": "Languages", "value": "JavaScript (ES6+), SQL"}]
    groups = [generation.Group(name="Backend", skills=["Redis", "Spring Boot", "Redis"]),
              generation.Group(name="Languages", skills=["JavaScript"])]
    assert generation.group_skills(skills, groups, str(skills)) == [
        {"name": "Backend", "value": "Redis (Caching/Locks), Spring Boot 3, PostgreSQL"},
        {"name": "Languages", "value": "JavaScript (ES6+), SQL"}]


def test_failed_pdf_resumes_checkpoint_without_new_gemini_call(app, monkeypatch):
    original = service.render
    with monkeypatch.context() as patch:
        def fail(*args):
            raise service.HTTPException(422, "Template overflow")
        patch.setattr(service, "render", fail)
        assert app.submit().status_code == 422
    assert service.render is original
    assert app.db.events == ["hold", "dispatch", "checkpoint"]
    assert app.submit(templateName="classic").json()["charged_credits"] == 3
    assert len(app.calls) == app.db.events.count("verified_ready") == 1


def test_authentication_and_disabled_generation(app, monkeypatch):
    with monkeypatch.context() as patch:
        patch.delitem(main.app.dependency_overrides, main.verify_user_only)
        assert app.submit().status_code in (401, 403)
    monkeypatch.setattr(service, "TAILOR_REMOTE_ALLOWED", False)
    assert app.submit().status_code == 503
    assert not app.calls and not app.db.events


def test_raw_dates_stay_with_job_and_header_details_stay_local():
    profile = import_text("Sam Hill\nsam@example.org\nClinical Practice\nNurse\n2020-2024\n- Assisted with triage.")
    resume, sources, data = generation.prepare(profile, "Nurse")
    assert "2020-2024" in sources
    assert "Sam Hill" not in str(data) and "sam@example.org" not in str(data)
    assert resume["personal_info"]["fullName"] == "Sam Hill"
