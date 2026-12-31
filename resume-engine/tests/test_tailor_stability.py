"""Offline only. All provider, account, lease and debit boundaries use doubles."""
import json
import os
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

import test_tailor_quality as existing
from fastapi import HTTPException
from app.generator import PreviewError
from app.services.tailor import service, telemetry
from app.services.tailor.ingest import import_file


class Imports(TestCase):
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
        for code in (400, 429, 503):
            with self.subTest(code=code), workflow() as env:
                env.provider.side_effect = existing.gemini.APIError(code, {"error": {"message": "schema SECRET candidate@example.org"}})
                with self.assertLogs("uvicorn.error", level="INFO") as logs, self.assertRaises(HTTPException) as error:
                    with telemetry.baseline("tailor"):
                        env.submit()
                self.assertEqual(env.actions, ["hold", "dispatch", "fail"])
                self.assertNotIn("SECRET", str(logs.output) + str(error.exception.detail))
                self.assertNotIn("candidate@example.org", str(logs.output))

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

    def test_truncated_response_is_free(self):
        with workflow() as env:
            env.provider.return_value.candidates[0].finish_reason = existing.gemini.types.FinishReason.MAX_TOKENS
            env.provider.return_value.text = '{"edits":[{"id":1,"text":"' + existing.GOOD + '"},{"id":2,"text":"incom'
            with self.assertRaises(HTTPException):
                env.submit()
            self.assertEqual(env.actions, ["hold", "dispatch", "fail"])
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
            saved = UUID(error.exception.headers["X-Tailor-Job-Id"])
            result = env.submit(job_id=saved, review_only=True, template_name="classic")
            self.assertEqual(result["charged_credits"], 0)
            self.assertIn(existing.GOOD, env.read_pdf(result))
            self.assertEqual(env.submit()["charged_credits"], 0)
            self.assertEqual(env.provider.call_count, 1)
            self.assertNotIn("verified_ready", env.actions)


    def test_checkpoint_or_finalize_interruption_is_recoverable(self):
        for stage in ("checkpoint", "finalize"):
            with self.subTest(stage=stage), workflow() as env:
                def save(db, name, **kwargs):
                    if stage == "checkpoint" and name == "checkpoint_tailor_edits":
                        return False
                    return env.rpc(db, name, **kwargs)

                def transition(db, owner, job, action, payload=None):
                    if stage == "finalize" and action == "verified_ready":
                        return "unverified"
                    return env.transition(db, owner, job, action, payload)

                with (patch.object(service, "rpc", save), patch.object(service, "transition", transition),
                      self.assertRaises(HTTPException) as error):
                    env.submit()
                saved = UUID(error.exception.headers["X-Tailor-Job-Id"])
                result = env.submit(job_id=saved, review_only=True)
                self.assertEqual((result["charged_credits"], env.provider.call_count), (0, 1))
                self.assertIn(existing.GOOD, env.read_pdf(result))

    def test_merge_interruption_replays_original_proposal(self):
        with workflow() as env:
            with patch.object(service, "apply_proposal", side_effect=RuntimeError()), self.assertRaises(HTTPException) as error:
                env.submit()
            saved = UUID(error.exception.headers["X-Tailor-Job-Id"])
            result = env.submit(job_id=saved, review_only=True)
            self.assertIn(existing.GOOD, env.read_pdf(result))
            self.assertEqual(result["charged_credits"], 0)
            self.assertEqual(env.provider.call_count, 1)
            self.assertNotIn("verified_ready", env.actions)

    def test_unchanged_document_downloads_free(self):
        for edits in ([], [dict(id=0, text="Wrote documentation.")]):
            with workflow() as env:
                env.provider.return_value.text = json.dumps(dict(summary="", edits=edits))
                result = env.submit()
                self.assertEqual((result["mode"], result["charged_credits"]), ("no_changes", 0))
                self.assertEqual(env.submit()["mode"], "no_changes")
                docx = env.submit(job_id=UUID(result["job_id"]), export_format="docx")
                for output in (env.read_pdf(result), env.read_word(docx)):
                    self.assertIn(existing.TASKS, output)
                self.assertEqual(env.provider.call_count, 1)
                self.assertEqual(env.actions, ["hold", "dispatch"])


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
