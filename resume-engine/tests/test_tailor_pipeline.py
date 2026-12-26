"""Exercise the real SDK with a synthetic HTTP transport and verify real offline exports."""
import base64
import json
from time import perf_counter

import fakeredis
import httpx
import pymupdf
from google.genai import types

from app.services.tailor import staging
from app.services.tailor.contracts import LocalRequest

SOURCE = """Example Candidate
fixture@example.org
Experience
Backend Engineer | Sample Studio | Jan 2020 - Dec 2024
- Developed REST APIs for the internal payment reconciliation platform using Spring Boot.
- Reduced response time by 35% using PostgreSQL indexing and execution plan analysis.
- Automated daily international account reconciliation checks for the finance operations team using Python and SQL.
Skills
Languages: Python, SQL"""


def test_verified_summary_export_cache_revert_and_layout(monkeypatch):
    redis = fakeredis.FakeRedis()
    limits = staging.Limits(10, 10000, 10, 10000, 100000)
    settings = staging.PilotSettings("synthetic", "test", "synthetic", limits, limits, (1000, 4000),
                                     policy="approved-client-processing")
    monkeypatch.setattr(staging, "pilot_settings", lambda env: settings)
    monkeypatch.setattr(staging, "get_redis_client", lambda: redis)
    events, edits, cache = [], [], {}
    job = {"job_id": "test-job", "lease_token": "test-lease", "status": "claimed"}

    def claim(*args):
        return {**job, "status": "ready" if cache else "claimed"}

    def transition(db, owner, current, action, verified=None):
        events.append(action)
        if action == "verified_ready":
            assert verified["report"]["pdf_text_check"] == "passed"
            cache.update(verified)
        return {"hold": "held", "dispatch": "dispatched", "verified_ready": "ready"}[action]

    def rpc(db, name, **kwargs):
        if name == "checkpoint_tailor_edits":
            events.append("checkpoint")
            edits.extend(kwargs["p_edits"])
            return True
        if name == "get_tailor_result":
            return cache
        if name == "find_tailor_job":
            return claim()
        assert name == "tailor_render_checkpoint"
        return {"edits": edits, "state": "ready"}

    def respond(request):
        events.append("http")
        data = json.loads(json.loads(request.content)["contents"][0]["parts"][0]["text"])
        assert "Sample Studio" not in request.content.decode() and "fixture@example.org" not in request.content.decode()
        assert data["space"]["mode"] == "one_page"
        bullets = sorted(data["source_bullets"], key=lambda b: b["id"])
        assert len(bullets) == 3
        first, second, third = bullets
        ids = [b["id"] for b in bullets]
        proposal = first["text"].replace("Developed", "Built").replace("using", "with")
        summary = ("Backend Engineer who " + proposal[0].lower() + proposal[1:-1]
                   + " and " + second["text"].lower().replace("postgresql", "PostgreSQL") + " " + third["text"])
        patch = {"bullets": [{"id": first["id"], "parent_id": first["parent_id"],
                              "text": proposal, "evidence_ids": [first["id"]]}],
                 "summary": {"evidence_ids": ids, "sentence_evidence": [ids[:2], ids[2:]], "text": summary}}
        return httpx.Response(200, json={"candidates": [{"finishReason": "STOP",
            "content": {"parts": [{"text": json.dumps(patch)}]}}]})

    client = staging.genai.Client
    monkeypatch.setattr(staging, "claim", claim)
    monkeypatch.setattr(staging, "rpc", rpc)
    monkeypatch.setattr(staging, "transition", transition)
    monkeypatch.setattr(staging.genai, "Client", lambda **kwargs: client(
        api_key="synthetic", http_options=types.HttpOptions(client_args={"transport": httpx.MockTransport(respond)})))
    request = LocalRequest(resume_text=SOURCE, processing_consent=True, layout_mode="one_page",
                           job_description="Required: REST APIs, Spring Boot, PostgreSQL, Python, SQL")

    def run(**changes):
        start = perf_counter()
        result = staging.run_tailoring_request(request.model_copy(update=changes), None, "owner")
        elapsed = (perf_counter() - start) * 1000
        print("fixture elapsed ms", round(elapsed, 2))
        assert isinstance(result, dict) and result["mode"] == "ai_verified"
        return result

    initial = run()
    assert initial["charged_credits"] == 3 and len(edits) == 2 and edits[1]["id"] == "summary"
    assert run()["charged_credits"] == 0
    assert run(template_name="classic", layout_mode="two_page")["charged_credits"] == 0
    restored = run(review_only=True, restore_edit_ids=[edit["id"] for edit in edits])
    with pymupdf.open(stream=base64.b64decode(restored["pdf_base64"]), filetype="pdf") as document:
        text = " ".join(document[0].get_text().split())
        assert "Developed REST APIs" in text and "Built REST APIs" not in text and "Engineer who" not in text
    assert run(review_only=True, export_format="docx")["docx_base64"]
    assert events == ["hold", "dispatch", "http", "checkpoint", "verified_ready"]
