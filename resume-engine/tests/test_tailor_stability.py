"""Offline only. All provider, account, lease and debit boundaries use doubles."""
import json
import os
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID, uuid4

import test_tailor_quality as existing
from fastapi import HTTPException
from app.generator import PreviewError
from app.services.tailor import generation as g, service, telemetry
from app.services.tailor.alignment import improvement, job_weights
from app.services.tailor.ingest import import_file, import_text
from app.services.tailor.validation import edit_reason, safe_summary


class Rewriting(TestCase):
    def test_meaning_and_usefulness(self):
        for original, rewrite in (
            ("Responsible for generating reports using SQL.", "Generated reports with SQL."),
            (existing.WEAK, existing.ENGINEERED),
            ("Built REST APIs in Java and tested services in Python.", existing.GOOD),
            ("Responsible for building Java APIs and Python scripts.", "Built Java APIs and Python scripts."),
            ("Responsible for integrating MySQL into PostgreSQL.", "Integrated MySQL into PostgreSQL."),
            ("Reduced API latency by 35% using Redis.", "Cut API response time by 35% using Redis."),
            ("Assisted the development team with API integration.",
             "Supported API integration in collaboration with the development team."),
            ("Worked on developing backend applications using Java and Spring Boot and integrated REST APIs "
             "to support communication between different application modules.",
             "Built backend applications with Java and Spring Boot, integrating REST APIs to enable "
             "communication between application modules."),
        ):
            with self.subTest(rewrite=rewrite):
                self.assertIsNone(edit_reason(original, rewrite))
                self.assertGreater(improvement(original, rewrite, job_weights(existing.ROLE)), 0)
                args = g.prepare(import_text("Experience\nDeveloper | Example | 2020 - Present\n- " + original),
                                 existing.ROLE)
                try:
                    result = g.apply_proposal(*args, existing.proposal(rewrite))
                except g.NoImprovement as error:
                    result = error.document
                self.assertIsNotNone(result)
                self.assertEqual(result["resume"]["experience"][0]["descriptionPoints"], [rewrite])

    def test_protected_relationships(self):
        for original, wrong in (
            ("Built REST APIs in Java and tested services in Python.", existing.SWAPPED),
            ("Responsible for building Java APIs and Python scripts.", "Built Python APIs and Java scripts."),
            ("Built Vue components and Scala services.", "Built Scala components and Vue services."),
            ("Integrated data from MySQL into PostgreSQL.", existing.REVERSED),
            ("Responsible for integrating MySQL into PostgreSQL.", "Integrated PostgreSQL into MySQL."),
            ("Reduced API latency by 35% using Redis.", "Reduced infrastructure costs by 35% using Redis."),
            ("Reduced API latency by 35% using Redis.", "Improved API latency by 60% using Redis."),
            ("Assisted the development team with API integration.", "Led API integration across the development team."),
        ):
            with self.subTest(wrong=wrong):
                self.assertIsNotNone(edit_reason(original, wrong))
                self.assertFalse(safe_summary(original, wrong))
        for word in ("microservices", "multithreading", "SOAP", "Kubernetes", "AWS",
                     "distributed architecture", "role-based access control"):
            self.assertIsNotNone(edit_reason(existing.JAVA, existing.JAVA[:-1] + " with " + word + "."))

    def test_missing_suffix_and_unrelated_metrics(self):
        source = "Responsible for reducing latency by 25%."
        self.assertEqual(g.recover_tail(source, "Reduced latency."), "Reduced latency by 25%.")
        self.assertIsNone(g.recover_tail(source, "Reduced costs."))

    def test_no_bullet_summary_recovery(self):
        source = "Skills\nTools: Java, Git\nExperience\nDeveloper | Firm | 2023 - Present\n- Built Java APIs."
        local = g.local_match(import_text(source), "Java developer using Git")
        self.assertIn("Java", local["resume"]["summary"])
        self.assertNotIn("Kubernetes", local["resume"]["summary"])

    def test_industry_terms_from_explicit_source(self):
        self.assertIsNone(edit_reason("Responsible for documenting standard operating procedures (SOPs).",
                                      "Documented SOPs."))
        self.assertIsNotNone(edit_reason("Responsible for documenting operating procedures.",
                                         "Documented SOPs."))
        self.assertIsNone(edit_reason("Reviewed production incidents using Tableau.",
                                      "Using Tableau, reviewed production incidents."))
        self.assertFalse(safe_summary("Junior analyst\nSenior engineer", "Senior analyst with skills in Java."))

    def test_text_json_docx_and_latex_imports(self):
        from io import BytesIO
        from docx import Document
        from app.services.tailor.docx_export import render_docx
        rows = ["Morgan Ellis", "Projects", "Catalog | Python", "- Built a platform integrating",
                "Redis and PostgreSQL", "Research Portal | Java", "- Documented API behavior."]
        doc = Document()
        for row in rows:
            doc.add_paragraph(row)
        stream = BytesIO()
        doc.save(stream)
        raw = import_file("resume.txt", "\n".join(rows).encode())
        word = import_file("resume.docx", stream.getvalue(), advanced=True)
        structured = import_file("resume.json", json.dumps(raw["resume"]).encode())
        for profile in (raw, word, structured):
            projects = profile["resume"]["projects"]
            self.assertEqual(len(projects), 2)
            self.assertIn("integrating Redis and PostgreSQL", projects[0]["descriptionPoints"][0])
        tex = rb"\begin{document}\section{Projects} Catalog \begin{itemize}\item Built Python services.\end{itemize}\end{document}"
        self.assertIn("Built Python services", import_file("resume.tex", tex, advanced=True)["source"])
        self.assertTrue(render_docx(raw["resume"]).startswith(b"PK"))

    def test_quota_grouping(self):
        def slots(keys):
            return tuple(k.project for k in existing.registry.credentials({
                "GOOGLE_API_KEYS": ",".join(keys), "TAILOR_PROJECT_IDS": os.environ["TAILOR_PROJECT_IDS"]}))

        with patch.dict(os.environ, TAILOR_PROJECT_IDS=""):
            self.assertEqual(slots(["key1", "key2"]), ("shared", "shared"))
        with patch.dict(os.environ, TAILOR_PROJECT_IDS="alpha,alpha,beta"):
            first, second, third = slots(["key1", "key2", "key3"])
            self.assertEqual(first, second)
            self.assertNotEqual(second, third)


@contextmanager
def workflow():
    # Reuse the unchanged suite's provider and persistent checkpoint doubles.
    case = existing.ExportPipeline("test_full_generation")
    try:
        case.setUp()
        yield case
    finally:
        case.doCleanups()


class Reliability(TestCase):
    def test_errors_and_private_logs(self):
        for code, reason in [(400, "schema"), (429, "rate_limit"), (503, "outage")]:
            with self.subTest(code=code), workflow() as env:
                env.provider.side_effect = existing.gemini.APIError(code, {"error": {"message": "schema SECRET candidate@example.org"}})
                with self.assertLogs("uvicorn.error", level="INFO") as logs, telemetry.baseline("tailor"):
                    result = env.submit()
                self.assertEqual(result["fallback"], reason)
                self.assertEqual(env.provider.call_count, 1)
                self.assertEqual(env.actions, ["hold", "dispatch", "fail"])
                self.assertEqual(result["charged_credits"], 0)
                self.assertNotIn("SECRET", str(logs.output))
                self.assertNotIn("candidate@example.org", str(logs.output))
                self.assertIn('"provider_status":' + str(code), str(logs.output))

    def test_daily_quota_and_explicit_retry(self):
        with workflow() as env:
            db = {}
            env.redis.get.side_effect = db.get
            env.redis.set.side_effect = lambda key, value, ex: db.update({key: value})
            existing.gateway.ProviderBudget.return_value.admit.return_value = ("rpd", None)
            existing.gateway.ProviderBudget.return_value.scope = "project"
            result = env.submit()
            self.assertEqual(result["fallback"], "daily")
            self.assertEqual(env.actions, ["hold", "fail"])
            self.assertEqual(env.provider.call_count, 0)
            self.assertEqual(result["charged_credits"], 0)
            with self.assertRaises(HTTPException) as busy:
                env.submit(regenerate_from=UUID(result["job_id"]))
            self.assertEqual(busy.exception.status_code, 429)
            replay = env.submit(job_id=UUID(result["job_id"]), export_format="docx")
            self.assertIn("Inventory", env.read_word(replay))
            self.assertEqual(env.provider.call_count, 0)

    def test_intentional_regeneration_and_previous_preview(self):
        with workflow() as env:
            db = {}
            env.redis.get.side_effect = db.get
            env.redis.set.side_effect = lambda key, value, ex: db.update({key: value})
            env.redis.delete.side_effect = lambda key: db.pop(key, None)
            success = env.provider.return_value.text
            env.provider.return_value.text = '{"edits":[],"summary":""}'
            first = env.submit()
            self.assertEqual(first["fallback"], "already_optimized")
            self.assertTrue(env.submit()["cached"])
            self.assertEqual(env.provider.call_count, 1)
            env.provider.return_value.text = success
            env.job["job_id"] = str(uuid4())
            previous = UUID(first["job_id"])
            with patch.object(service, "time", return_value=first["retry_at"] + 1):
                second = env.submit(regenerate_from=previous)
            self.assertEqual(second["mode"], "ai_verified")
            self.assertEqual(second["charged_credits"], 3)
            self.assertEqual(env.submit()["charged_credits"], 0)
            self.assertEqual(env.submit(job_id=previous)["mode"], first["mode"])
            self.assertEqual(env.provider.call_count, 2)
            self.assertEqual(env.actions.count("verified_ready"), 1)

    def test_all_templates_and_multiple_pages(self):
        with workflow() as env:
            longer = existing.RESUME.replace("Projects\n", "".join(
                f"- Reviewed report {i} for regional project planning and documented outstanding issues.\n"
                for i in range(1, 49)) + "Projects\n")
            result = env.submit(resume_text=longer)
            import base64
            import pymupdf
            with pymupdf.open(stream=base64.b64decode(result["pdf_base64"]), filetype="pdf") as pdf:
                self.assertGreater(len(pdf), 1)
            for name in ("classic", "base_template", "modern_line", "professional", "elegant", "one_column"):
                with self.subTest(template=name):
                    replay = env.submit(resume_text=longer, job_id=UUID(result["job_id"]), template_name=name)
                    self.assertEqual(replay["charged_credits"], 0)
                    text = env.read_pdf(replay)
                    self.assertIn(existing.GOOD, text)
                    self.assertIn("Reviewed report 22", text)
                    self.assertIn("Reviewed report 48", text)
            self.assertEqual(env.provider.call_count, 1)

    def test_truncated_response_preserves_verified_edit(self):
        with workflow() as env:
            env.provider.return_value.candidates[0].finish_reason = existing.gemini.types.FinishReason.MAX_TOKENS
            env.provider.return_value.text = '{"edits":[{"id":1,"text":"' + existing.GOOD + '"},{"id":2,"text":"incom'
            result = env.submit()
            self.assertIn(existing.GOOD, env.read_pdf(result))
            self.assertEqual(env.provider.call_count, 1)

    def test_competing_request_and_insufficient_credits(self):
        with workflow() as env:
            env.redis.lock.return_value.acquire.return_value = False
            with self.assertRaises(HTTPException) as conflict:
                env.submit()
            self.assertEqual(conflict.exception.status_code, 409)
            env.redis.lock.return_value.acquire.return_value = True
            with patch.object(service, "transition", return_value="insufficient"):
                with self.assertRaises(HTTPException) as insufficient:
                    env.submit()
            self.assertEqual(insufficient.exception.status_code, 402)
            self.assertEqual(env.provider.call_count, 0)

    def test_failed_export_releases_hold(self):
        with workflow() as env:
            with patch.object(service.ResumeGenerator, "render_preview", side_effect=PreviewError("compiler_timeout")):
                with self.assertRaises(HTTPException) as error:
                    env.submit()
            self.assertEqual(error.exception.status_code, 503)
            self.assertEqual(env.row["state"], "expired")
            self.assertEqual(env.submit()["charged_credits"], 0)
            self.assertEqual(env.provider.call_count, 1)
            self.assertNotIn("verified_ready", env.actions)


class QuotaAndConcurrency(TestCase):
    """Run Redis Lua locally with the optional fakeredis[lua] development dependency."""
    def setUp(self):
        try:
            from fakeredis import FakeRedis
            import lupa  # noqa: F401
        except ImportError:
            self.skipTest("Install fakeredis[lua] for Redis concurrency coverage")
        self.client = FakeRedis(decode_responses=True)

    def test_lua_limits_and_accounting(self):
        from app.services.ai_gateway.quota import ProviderBudget, Limits
        limits = Limits(30, 50000, 2)
        budget = ProviderBudget(self.client, "unit", limits, limits)
        slots = ("a", "a", "b")
        reservations = []
        for _ in range(4):
            state, ticket = budget.admit("applicant", 500, output_tokens=100, project_ids=slots)
            self.assertEqual(state, "admitted")
            reservations.append(ticket)
            for _ in range(2):
                budget.reconcile(ticket, 250, spend_micros=0, output_tokens=75, thinking_tokens=10)
        for index in (2, 5):
            row = self.client.hgetall(reservations[0].keys[index])
            self.assertEqual(row["rpd:a"], "2")
            self.assertEqual(row["rpd:b"], "2")
            self.assertEqual(row["tokens"], str(4 * 335))
            self.assertEqual(row["actual_output"], "300")
        self.assertEqual(budget.admit("second", 20, project_ids=slots)[0], "rpd")
        self.assertEqual(budget.admit("applicant", 20, project_ids=("shared", "shared"))[0], "rpd")

    def test_two_concurrent_submissions(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        with workflow() as env, patch.object(service, "get_redis_client", return_value=self.client):
            started, resume = Event(), Event()
            def waiting_provider(**kwargs):
                started.set()
                self.assertTrue(resume.wait(10))
                return env.provider.return_value
            env.provider.side_effect = waiting_provider
            with ThreadPoolExecutor(max_workers=2) as executor:
                first = executor.submit(env.submit)
                self.assertTrue(started.wait(5))
                try:
                    with self.assertRaises(HTTPException) as blocked:
                        env.submit()
                    self.assertEqual(blocked.exception.status_code, 409)
                finally:
                    resume.set()
                self.assertEqual(first.result()["charged_credits"], 3)
            self.assertEqual(env.submit()["charged_credits"], 0)
            self.assertEqual(env.provider.call_count, 1)
            self.assertEqual(env.actions.count("verified_ready"), 1)
