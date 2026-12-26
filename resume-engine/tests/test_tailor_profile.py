from types import SimpleNamespace

import pytest

from app.services.tailor import profile
from app.services.tailor.requirements import extract_requirements
from app.services.tailor.selection import select_profile

RESUME = '{"skills":[{"name":"Languages","value":"Python"}]}'
OWNER = "synthetic-owner"


class ProfileStore:
    """A strict stand-in that enforces the queries used by the profile adapter."""
    def __init__(self):
        self.resume = {"id": "saved", "resume_name": "Resume", "resume_text": RESUME,
                       "tailor_source_version": 1}
        self.rows = []
        self.table_name = None
        self.filters = {}
        self.backfills = 0

    def table(self, name):
        self.table_name = name
        self.filters = {}
        return self

    def select(self, columns):
        return self

    def eq(self, key, value):
        self.filters[key] = value
        return self

    def limit(self, count):
        assert count == 1
        return self

    def order(self, key, desc=False):
        assert key == "revision" and desc
        return self

    def rpc(self, name, parameters):
        assert name == "write_resume_profile"
        assert parameters["p_owner"] == OWNER and parameters["p_resume"] == "saved"
        assert parameters["p_source_version"] == self.resume["tailor_source_version"]
        self.backfills += 1
        self.rows.append({
            **{key: parameters["p_" + parameter] for key, parameter in (
                ("content_digest", "digest"), ("parser_version", "parser"),
                ("profile", "profile"), ("warnings", "warnings"), ("source_version", "source_version")
            )},
            "revision": len(self.rows) + 1,
        })
        self.table_name = "rpc"
        return self

    def execute(self):
        if self.table_name == "user_resumes":
            assert self.filters["id"] == "saved"
            data = [self.resume] if self.filters["user_id"] == OWNER else []
        else:
            if self.table_name == "resume_profiles":
                assert self.filters == {"source_resume_id": "saved", "owner_id": OWNER}
            data = self.rows[-1:]
        return SimpleNamespace(data=data)


def test_owned_backfill_reuse_and_stale_revision(monkeypatch):
    db = ProfileStore()
    assert profile.get_profile(db, OWNER, "saved")["revision"] == 1
    with monkeypatch.context() as patch:
        patch.setattr(profile, "import_text", lambda text: pytest.fail("Cached source was reparsed"))
        assert profile.get_profile(db, OWNER, "saved", 1)["revision"] == 1

    with pytest.raises(profile.ProfileNotFound):
        profile.get_profile(db, "other-user", "saved")

    db.resume["tailor_source_version"] += 1
    db.resume["resume_text"] = RESUME.replace("Python", "C++")
    with pytest.raises(profile.ProfileConflict):
        profile.get_profile(db, OWNER, "saved", 1)
    updated = profile.get_profile(db, OWNER, "saved")
    assert updated["revision"] == 2 and updated["resume"]["skills"][0]["value"] == "C++"
    assert db.backfills == 2


def test_auto_selection_requires_scope_identity_and_unique_winner(monkeypatch):
    from app.services.tailor import selection
    from app.services.tailor.ingest import import_text
    base = '{"personal_info":{"fullName":"Maya Rao","email":"maya@example.com"},'
    first = import_text(base + RESUME[1:])
    best = import_text(base + RESUME[1:].replace("Python", "PostgreSQL"))
    profiles = {"first": first, "best": best}
    monkeypatch.setattr(selection, "get_profile", lambda database, owner, identifier: profiles[identifier])
    criteria = extract_requirements("PostgreSQL required")
    assert select_profile(None, OWNER, ["first", "best"], criteria)[0] == best
    with pytest.raises(ValueError, match="no verified candidate grouping"):
        select_profile(None, OWNER, None, criteria)
    with pytest.raises(ValueError, match="match equally"):
        select_profile(None, OWNER, ["first", "best"], extract_requirements("Kafka required"))
    best["resume"]["personal_info"]["email"] = "a-different-user@example.com"
    with pytest.raises(ValueError, match="identity"):
        select_profile(None, OWNER, ["first", "best"], criteria)


def test_api_flag_preserves_legacy_and_gates_local_calls(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main

    monkeypatch.setattr(main, "verify_user_and_tokens", lambda credentials: {"user_id": OWNER, "current_tokens": 3})
    monkeypatch.setattr(main, "verify_user_only", lambda credentials: {"user_id": OWNER})
    monkeypatch.setattr(main, "check_user_rate_limit", lambda *_: None)
    monkeypatch.setattr(main, "log_generation", lambda *_: None)
    debits = []
    monkeypatch.setattr(main, "deduct_token_and_log", lambda *a, cost: debits.append(cost))
    monkeypatch.setattr(main, "execute_tailor_chain", lambda *a, **kw: {"latex_code": "legacy"})
    client = TestClient(main.app)
    headers = {"Authorization": "Bearer mock", "Idempotency-Key": "test-key"}
    payload = {"resumeText": "Experience\nExample Corp\n- Built an API", "jobDescription": "Python required"}
    monkeypatch.setattr(main, "TAILOR_V2_ENABLED", False)
    assert client.post("/api/ai/tailor", json=payload, headers=headers).json() == {"latex_code": "legacy"}

    monkeypatch.setattr(main, "TAILOR_V2_ENABLED", True)
    reply = client.post("/api/ai/tailor", json=payload, headers=headers)
    assert reply.status_code == 200
    assert reply.json()["mode"] == "review_required"
    assert debits == [3]

    response = client.post("/api/ai/tailor", json={**payload, "jobDescription": " "}, headers=headers)
    assert response.status_code == 422
    assert payload["resumeText"] not in response.text
