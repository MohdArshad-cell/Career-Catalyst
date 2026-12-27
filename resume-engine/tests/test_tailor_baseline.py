import json

import httpx
import pytest
from google import genai
from google.genai import types

from app.services import llm_client, tailor_service
from app.services.tailor import telemetry


@pytest.mark.parametrize("raw,cached,retry,logical", [
    (True, False, False, 3), (False, False, False, 2),
    (True, True, False, 2), (False, True, True, 1),
])
def test_synthetic_pipeline_baseline(monkeypatch, tmp_path, raw, cached, retry, logical):
    profile = {"skills": [{"name": "Database", "value": "PostgreSQL"}]}
    jd = {"must_have_tech_skills": ["PostgreSQL"]}
    seen = []
    def respond(request):
        seen.append(request)
        if retry and len(seen) == 1:
            return httpx.Response(429, json={"error": {"message": "quota"}})
        prompt = request.content.decode()
        answer = jd if "must_have_tech_skills" in prompt else profile
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": json.dumps(answer)}]}}],
            "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 5},
        })

    transport = httpx.MockTransport(respond)
    client = genai.Client(api_key="synthetic-test-key", http_options=types.HttpOptions(
        retry_options=types.HttpRetryOptions(attempts=1),
        client_args={"transport": transport, "event_hooks": {"request": [telemetry.on_request]}},
    ))
    monkeypatch.setattr(llm_client, "_get_client", lambda *args: client)
    monkeypatch.setattr(llm_client, "get_api_key", lambda: "synthetic-test-key")
    monkeypatch.setattr(llm_client, "lock_api_key", lambda key: None)
    monkeypatch.setattr(llm_client.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(tailor_service, "check_semantic_cache", lambda text: jd if cached else None)
    monkeypatch.setattr(tailor_service, "cache_jd_analysis", lambda *args: None)
    def render(self, name, data):
        assert data["skills"] == profile["skills"]
        (tmp_path / "resume.tex").write_text("PostgreSQL")
        (tmp_path / "resume.pdf").write_bytes(b"fixture")
        return {"session_dir": str(tmp_path), "pdf_path": str(tmp_path / "resume.pdf")}
    monkeypatch.setattr(tailor_service.ResumeGenerator, "generate", render)
    try:
        if retry:
            with pytest.raises(llm_client.ProviderUnavailable) as failure:
                tailor_service.execute_tailor_chain(json.dumps(profile), "PostgreSQL required")
            assert failure.value.status == 429 and len(seen) == 1
            return
        with telemetry.baseline("tailor") as baseline:
            result = tailor_service.execute_tailor_chain(
                "Database: PostgreSQL" if raw else json.dumps(profile), "PostgreSQL required"
            )
        assert result["latex_code"] == "PostgreSQL"
        assert result["targeted_skills"] == []
        assert baseline.values["logical_calls"] == logical
        assert baseline.values["provider_attempts"] == len(seen) == logical
        assert baseline.values["input_tokens"] == logical * 12
        assert baseline.values["output_tokens"] == logical * 5
    finally:
        client.close()


@pytest.mark.parametrize("failure,status", [(503,503), (504,504), ("timeout",504)])
def test_legacy_tailor_provider_failure_is_bounded(monkeypatch, failure, status):
    calls = []
    def respond(request):
        calls.append(request)
        assert request.extensions["timeout"]["read"] == 20
        if failure == "timeout":
            raise httpx.ReadTimeout("timeout", request=request)
        return httpx.Response(failure, json={"error":{"code":failure,"message":"synthetic"}})

    monkeypatch.setattr(llm_client, "get_api_key", lambda: "fixture")
    monkeypatch.setattr(tailor_service, "check_semantic_cache", lambda jd: {"must_have_tech_skills":[]})
    with genai.Client(api_key="fixture", http_options=types.HttpOptions(
            client_args={"transport":httpx.MockTransport(respond)})) as client:
        monkeypatch.setattr(llm_client, "_get_client", lambda *args: client)
        with pytest.raises(llm_client.ProviderUnavailable) as error:
            tailor_service.execute_tailor_chain('{"skills":[]}', "Sample job")
    assert error.value.status == status
    assert len(calls) == 1


@pytest.mark.parametrize("status", [429, 503, 504])
def test_legacy_failure_avoids_billing(monkeypatch, status):
    from fastapi.testclient import TestClient
    from app import main

    monkeypatch.setattr(main, "TAILOR_V2_ENABLED", False)
    monkeypatch.setattr(main, "verify_user_and_tokens", lambda _: {"user_id":"owner","current_tokens":10})
    monkeypatch.setattr(main, "check_user_rate_limit", lambda *_: None)
    monkeypatch.setattr(main, "log_generation", lambda *_: None)
    monkeypatch.setattr(main, "deduct_token_and_log", lambda *a, **k: pytest.fail("charged on failure"))
    def unavailable(*args, **kwargs):
        raise llm_client.ProviderUnavailable(status)
    monkeypatch.setattr(main, "execute_tailor_chain", unavailable)
    response = TestClient(main.app).post("/api/ai/tailor", headers={"Authorization":"Bearer fixture"},
                                        json={"resume_text":"Sample", "job_description":"Sample job"})
    assert response.status_code == status
    assert "No credits were deducted" in response.json()["detail"]
