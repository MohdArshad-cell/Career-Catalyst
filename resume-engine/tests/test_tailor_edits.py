import json

import fakeredis
import httpx
import pytest
from google import genai
from google.genai import types

from app.services.tailor.contracts import EvidenceReport
from app.services.tailor.ingest import import_text
from app.services.tailor.matching import match_requirements
from app.services.tailor.quota import Limits, ProviderBudget
from app.services.tailor.requirements import extract_requirements
from app.services.tailor.rewrite import Patch, generate_patch, prepare_patch
from app.services.tailor.validation import merge_verified, verify_patch

SOURCE = """Maya Rao
maya@example.com
Experience
Engineer | Example Inc | 2020 - 2024
- Worked with the backend team to reduce REST API response time by 35% using Spring Boot and PostgreSQL.
Engineer | Hosting Inc | 2018 - 2019
- Reduced monthly hosting costs by 20%.
"""


def make_patch():
    profile = import_text(SOURCE)
    facts = profile["facts"]
    matches = match_requirements(extract_requirements("REST APIs and PostgreSQL required. Kafka preferred."), facts)
    report = EvidenceReport(requirements=matches, required_total=2, supported_by_profile=2)
    prepared = prepare_patch(report, facts, ["Maya Rao", "Example Inc"], max_input=6000)
    assert prepared is not None
    bullet = next(fact for fact in facts if fact.id in prepared.allowed_ids)
    patch = {
        "bullets": [{"id": bullet.id, "parent_id": bullet.parent_id, "evidence_ids": [bullet.id],
                     "text": "Reduced REST API response time by 35% with the backend team using Spring Boot and PostgreSQL."}]
    }
    return profile, prepared, patch


def test_patch_retains_team_outcomes_and_parent():
    profile, prepared, data = make_patch()
    facts = profile["facts"]
    patch = Patch.model_validate(data)
    accepted, restored = verify_patch(patch, facts, prepared.allowed_ids)
    assert accepted and not restored
    merged = merge_verified(profile["resume"], facts, accepted)
    assert merged["experience"][0]["descriptionPoints"] == [patch.bullets[0].text]
    assert merged["experience"][1] == profile["resume"]["experience"][1]

    patch.bullets[0].text = "Led a Kafka migration that cut API latency by 20%."
    accepted, restored = verify_patch(patch, facts, prepared.allowed_ids)
    assert not accepted and restored
    assert merge_verified(profile["resume"], facts, accepted) == profile["resume"]


@pytest.mark.parametrize(("status", "expected"), [
    (200, "proposed"), (429, "provider_quota"), (403, "provider_configuration"), (503, "provider_failed"),
])
def test_outbound_attempt_count_including_http_errors(status, expected):
    _, prepared, data = make_patch()
    assert "maya@example.com" not in prepared.contents and "Example Inc" not in prepared.contents
    attempts = []

    def respond(request):
        attempts.append(request)
        if status != 200:
            return httpx.Response(status, json={"error": {"message": "simulated"}})
        return httpx.Response(200, json={
            "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": json.dumps(data)}]}}],
            "usageMetadata": {"promptTokenCount": 1200, "candidatesTokenCount": 180},
        })

    transport = httpx.MockTransport(respond)
    quota = ProviderBudget(fakeredis.FakeRedis(), "test", Limits(8, 16000, 80), Limits(2, 8000, 10))
    with genai.Client(api_key="fake-test-key", http_options=types.HttpOptions(
        client_args={"transport": transport},
    )) as client:
        result, patch = generate_patch(client, "synthetic-model", prepared, quota, "synthetic")
    assert result == expected
    assert (patch is not None) == (status == 200)
    assert len(attempts) == 1



def test_failed_export_does_not_return_a_billable_result(monkeypatch):
    from app.services.tailor import orchestrator

    profile, prepared, patch = make_patch()
    monkeypatch.setattr(orchestrator, "prepare_patch", lambda *a, **k: prepared)
    calls = []
    def generate(*args):
        calls.append(args)
        return "proposed", Patch.model_validate(patch)
    monkeypatch.setattr(orchestrator, "generate_patch", generate)
    monkeypatch.setattr(orchestrator.ResumeGenerator, "render_preview", lambda *args: ("fixture", b"pdf"))
    monkeypatch.setattr(orchestrator, "check_pdf", lambda *args: (1, "", ["missing facts"]))
    result = orchestrator.rewrite_preview(resume=profile["resume"], facts=profile["facts"],
        report=EvidenceReport(requirements=[], required_total=0, supported_by_profile=0), template="one_column",
        client=None, model="synthetic", budget=None, owner="owner")
    assert result["status"] == "export_failed"
    assert "pdf_base64" not in result
    assert "verified_edits" not in result
    assert len(calls) == 1


def test_timeout_does_not_dispatch_a_second_request():
    _, prepared, _ = make_patch()
    requests = []
    def timeout(request):
        requests.append(request)
        raise httpx.ReadTimeout("synthetic timeout", request=request)
    transport = httpx.MockTransport(timeout)
    quota = ProviderBudget(fakeredis.FakeRedis(), "test", Limits(8, 16000, 80), Limits(2, 8000, 10))
    with genai.Client(api_key="fake-test-key", http_options=types.HttpOptions(
            client_args={"transport": transport})) as client:
        assert generate_patch(client, "synthetic-model", prepared, quota, "owner") == ("provider_failed", None)
    assert len(requests) == 1
