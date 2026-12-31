"""Offline regression checks. Run from resume-engine with unittest discover -s tests."""
import base64
import io
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4
from zipfile import ZipFile
from xml.etree import ElementTree

import pymupdf
from fastapi import HTTPException

from app.services.ai_gateway import gemini, gateway, registry
from app.services.tailor import service
from app.services.tailor.contracts import TailorRequest
from app.services.tailor.ingest import import_file, import_text


class Parsing(TestCase):
    def test_titles_and_wrapping(self):
        for name in ("Resume and Cover Letter Generator", "Health and Safety Initiative"):
            for gap in ("\n", "\n\n"):
                text = "Projects\nCareer Catalyst | Java\n- Built scalable APIs." + gap + name + "\n- Generated PDFs."
                projects = import_text(text)["resume"]["projects"]
                self.assertEqual([p["name"] for p in projects], ["Career Catalyst", name])
        wrapped = import_text("Career Catalyst | Java\n- Built a platform integrating\nRedis and PostgreSQL")
        self.assertEqual(wrapped["resume"]["projects"], [
            dict(name="Career Catalyst", tech_stack="Java",
                 descriptionPoints=["Built a platform integrating Redis and PostgreSQL"])])

    def test_pdf_link_and_layout(self):
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text((40, 50), "Projects\nPortal | Java\n- Built APIs.")
            page.insert_text((40, 120), "Research and Development\n- Generated PDFs.")
            uri = "https://github.com/example/project"
            page.insert_link(dict(kind=pymupdf.LINK_URI, **{"from": pymupdf.Rect(40, 50, 100, 65)}, uri=uri))
            profile = import_file("example.pdf", doc.tobytes())
        self.assertEqual(len(profile["resume"]["projects"]), 2)
        self.assertIn(uri, profile["resume"]["extra_links"])


WEAK = "Responsible for developing REST APIs using Java 17 and Spring Boot."
TASKS = "Responsible for building REST APIs in Java and testing services in Python."
GOOD = "Built REST APIs using Java and performed service testing with Python."
FLOW = "Responsible for integrating data from MySQL into PostgreSQL."
REVERSED = "Integrated data from PostgreSQL into MySQL."
ROLE = """Java 11 or Java 17
Spring Boot, REST APIs and Git
SQL and relational databases
Preferred: SOAP, WSDL, multithreading and microservices."""
RESUME = f"""Example Candidate
candidate@example.org | https://github.com/example
Summary
Software engineer. Reduced latency by 25%.
Skills
Languages: Ruby, Java 17, Python
Databases: Redis, MySQL
Tools: Git, Spring Boot, Git
Experience
Software Engineer | Example Labs | 2022 - Present
- Wrote documentation.
- {TASKS}
- {FLOW}
- Reduced latency by 25%.
Projects
Site | HTML
- Created a website.
Inventory | Java 17, Spring Boot
- {WEAK}
Education
Bachelor of Science | Example University | 2022"""
SUMMARY = ("Software engineer with experience in Java 17 and Spring Boot. "
           "Built REST APIs using Java and performed service testing with Python. "
           "Integrated data from MySQL into PostgreSQL. Reduced latency by 25%.")
ENGINEERED = "Engineered REST APIs with Java 17 and Spring Boot."
MIXED = {
    "summary": SUMMARY,
    "edits": [
        {"id": 0, "text": "Wrote documentation!"},
        {"id": 1, "text": GOOD},
        {"id": 2, "text": REVERSED},
        {"id": 3, "text": "Reduced latency by 75%."},
        {"id": 4, "text": "Created a website with Spring Boot."},
        {"id": 5, "text": ENGINEERED},
    ],
    "skills": [{"id": 1, "text": "MySQL, Redis, PostgreSQL"}],
}


class ExportPipeline(TestCase):
    """Real parser, single-call SDK boundary, positional merge, renderer and export readers.

    Only external services are doubles. State here represents persistent database rows.
    """
    def setUp(self):
        self.request = TailorRequest(resume_text=RESUME, job_description=ROLE,
                                     processing_consent=True, template_name="classic")
        self.job = dict(job_id=str(uuid4()), lease_token="lease", status="claimed")
        self.db, self.redis = MagicMock(), MagicMock()
        self.redis.get.return_value = None
        self.actions, self.row = [], {}
        self.client = self.enterContext(patch.object(gemini, "client"))
        cfg = registry.configure({"GOOGLE_API_KEYS": "mock", "AI_PROJECT_IDS": "project"})
        self.enterContext(patch.object(gateway, "settings", return_value=cfg))
        self.provider = self.client.return_value.models.generate_content
        self.provider.return_value = SimpleNamespace(
            candidates=[SimpleNamespace(finish_reason=gemini.types.FinishReason.STOP)],
            usage_metadata=None, text=json.dumps(MIXED))
        budget = MagicMock()
        budget.return_value.redis = self.redis
        budget.return_value.prefix = "quota:"
        budget.return_value.delay = 0
        budget.return_value.admit.return_value = ("admitted", SimpleNamespace(
            identifier="ticket", project_index=0, remaining=1, probe=False))
        self.redis.eval.return_value = 0
        self.enterContext(patch.object(gateway, "ProviderBudget", budget))
        self.enterContext(patch.multiple(service, TAILOR_REMOTE_ALLOWED=True, TAILOR_ATOMIC_CREDITS_ENABLED=True,
                                        get_redis_client=lambda: self.redis, claim=self.claim,
                                        transition=self.transition, rpc=self.rpc))
        self.query = self.db.table.return_value
        self.query.update.side_effect = self.save
        for method in ("eq", "gt", "is_"):
            getattr(self.query, method).return_value = self.query
        self.query.execute.return_value.data = [{"id": self.job["job_id"]}]
        service._downloads.clear()
        self.addCleanup(service._downloads.clear)

    def claim(self, database, owner, key, *_):
        self.assertEqual(owner, "owner")
        self.content_key = key
        return dict(self.job)

    def transition(self, database, owner, job, action, payload=None):
        self.actions.append(action)
        if action == "verified_ready":
            self.assertEqual(payload["report"]["pdf_text_check"], "passed")
            self.job["status"] = "ready"
            self.row["result"] = payload
        return {"hold": "held", "dispatch": "dispatched", "fail": "failed", "verified_ready": "ready"}[action]

    def save(self, values):
        self.row.update(json.loads(json.dumps(values)))
        self.job["status"] = values["state"]
        return self.query

    def rpc(self, database, name, **kw):
        if kw["p_owner"] != "owner" or kw.get("p_content_key", self.content_key) != self.content_key:
            return None
        if name == "find_tailor_job":
            return dict(self.job)
        self.assertEqual(kw["p_job"], self.job["job_id"])
        if name == "get_tailor_result":
            return self.row["result"]
        if name == "checkpoint_tailor_edits":
            self.row["approved_edits"] = kw["p_edits"]
            return True
        if name == "tailor_render_checkpoint":
            if not self.row.get("approved_edits"):
                return None
            return dict(state=self.job["status"], edits=self.row["approved_edits"], lease_token="lease")
        raise AssertionError(name)

    def submit(self, **updates):
        return service.run_tailoring_request(self.request.model_copy(update=updates), self.db, "owner")

    def read_pdf(self, result):
        with pymupdf.open(stream=base64.b64decode(result["pdf_base64"]), filetype="pdf") as document:
            self.assertIn("https://github.com/example",
                          [link.get("uri") for page in document for link in page.get_links()])
            return " ".join(" ".join(page.get_text() for page in document).split())

    def read_word(self, result):
        with ZipFile(io.BytesIO(base64.b64decode(result["docx_base64"]))) as doc:
            self.assertIn(b"https://github.com/example", doc.read("word/_rels/document.xml.rels"))
            return "".join(ElementTree.fromstring(doc.read("word/document.xml")).itertext())

    def test_full_generation(self):
        result = self.submit()
        self.assertEqual((result["mode"], result["charged_credits"]), ("ai", 3))
        self.assertEqual(self.row["result"]["mode"], "ai_verified")
        resume = self.row["approved_edits"][0]["resume"]
        self.assertEqual(resume["summary"], SUMMARY)
        self.assertEqual(resume["skills"][1], {"name": "Databases", "value": MIXED["skills"][0]["text"]})
        self.assertEqual(resume["experience"][0]["descriptionPoints"], [e["text"] for e in MIXED["edits"][:4]])
        self.assertEqual([p["name"] for p in resume["projects"]], ["Site", "Inventory"])
        self.assertEqual(resume["education"][0]["institution"], "Example University")
        self.assertEqual(self.submit()["charged_credits"], 0)
        service._downloads.clear()
        cached = self.submit()
        self.assertEqual(cached["pdf_base64"], result["pdf_base64"])
        self.assertEqual(cached["mode"], "ai")
        word = self.submit(job_id=UUID(result["job_id"]), export_format="docx")
        for output in (self.read_pdf(result), self.read_word(word)):
            for expected in (SUMMARY, "Example University", *(e["text"] for e in MIXED["edits"] + MIXED["skills"])):
                self.assertIn(expected, output)
        self.assertEqual(self.provider.call_count, 1)
        self.assertEqual(self.actions, ["hold", "dispatch", "verified_ready"])

    def test_other_account_and_expiry(self):
        job = UUID(self.submit()["job_id"])
        with self.assertRaises(HTTPException) as denied:
            service.run_tailoring_request(self.request.model_copy(update={"job_id": job}), self.db, "other")
        self.assertEqual(denied.exception.status_code, 409)
        self.row["approved_edits"] = None
        with self.assertRaises(HTTPException) as expired:
            self.submit(job_id=job)
        self.assertEqual(expired.exception.status_code, 409)
        self.assertEqual(self.provider.call_count, 1)

    def test_unusable_provider_response(self):
        for text in ("not a proposal", '{"summary":"","edits":[]}',
                     json.dumps(dict(summary="", edits=[dict(id=199, text="Bad address")])),
                     json.dumps(dict(summary=r"\input{file}", edits=[])),
                     json.dumps(dict(summary="", edits=[dict(id=0, text="Wrote documentation.")]))):
            with self.subTest(text=text):
                self.provider.return_value.text = text
                with self.assertRaises(HTTPException) as error:
                    self.submit()
                self.assertEqual(error.exception.status_code, 502)
                self.assertEqual(self.actions[-3:], ["hold", "dispatch", "fail"])
                self.assertFalse(self.row)

    def test_provider_timeout_no_retry(self):
        self.provider.side_effect = TimeoutError()
        with self.assertRaises(HTTPException):
            self.submit()
        self.assertEqual(self.actions, ["hold", "dispatch", "fail"])
        self.assertEqual(self.provider.call_count, 1)
