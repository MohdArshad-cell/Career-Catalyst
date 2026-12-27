from types import SimpleNamespace

import pytest

from app.services.tailor import profile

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
