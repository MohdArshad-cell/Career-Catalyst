"""Cover letter regression cases. No live provider requests."""
import base64
import json
import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fakeredis import FakeRedis
from fastapi import HTTPException
import pymupdf

from app.models import CoverLetterRequest
from app.services import cover_letter_service as letters, letter_editor, letter_export
from app.services.review_results import run_report
from app.services.tailor import telemetry
from app.services.tailor.export_checks import normalize

from app.services.cover_letter_service import supported_sentence


class LetterFacts(TestCase):
    def test_professional_writing_and_factual_boundaries(self):
        for evidence, proposal, allowed in [
            ("Created SQL queries for reporting.", "I wrote SQL queries to support reporting.", True),
            ("Fixed bugs in Java services.", "I resolved defects in Java services.", True),
            ("Built REST APIs using Spring Boot.", "I used Spring Boot to implement REST APIs.", True),
            ("Assisted with application testing.", "I independently led the entire application testing team.", False),
            ("Tested Java services.", "I tested Java services for ten international banks.", False),
            ("Built services using Redis.", "I built Redis.", False),
            ("Built services using Redis.", "I built Redis using services.", False),
            ("Assisted with application testing.", "I helped test the application.", True),
            ("SQL queries were created for reporting.", "To support reporting, I wrote SQL queries.", True),
            ("Built REST APIs using Spring Boot.", "For example, I used Spring Boot to implement REST APIs.", True),
            ("Reduced delays by 25% and lowered costs by 10%.", "I reduced costs by 25%.", False),
            ("Saved $3,000 annually.", "I saved $4,000 annually.", False),
            ("Built a booking form in Java.", "During my employment, I built a booking form in Java.", False),
        ]:
            with self.subTest(proposal=proposal):
                self.assertEqual(supported_sentence(proposal, evidence), allowed)

    def test_paraphrases_and_unsupported_scope(self):
        for source, proposal, expected in [
            ("Created SQL queries.", "I wrote SQL queries.", True),
            ("Fixed bugs in Java services.", "I resolved bugs in Java services.", True),
            ("Tested Java services.", "I tested Java services for ten banks.", False),
            ("Prepared monthly reports in Excel.", "I prepared monthly payroll reports in Excel.", False),
        ]:
            with self.subTest(proposal=proposal):
                self.assertEqual(supported_sentence(proposal, source), expected)

    def test_scope_and_attribution(self):
        self.assertTrue(supported_sentence("Using Excel, I prepared monthly reports.",
                                           "Prepared monthly reports in Excel."))
        for extra in ("in 2024", "for 30 clients", "for three years", "at Contoso", "using Rust",
                      "for retail customers", "for healthcare", "as a certified engineer", "independently"):
            with self.subTest(extra=extra):
                self.assertFalse(supported_sentence("I tested Java services " + extra + ".", "Tested Java services."))
        self.assertFalse(supported_sentence("I tested Java services.", "Assisted with testing Java services."))
        self.assertFalse(supported_sentence("I built Redis.", "Built services using Redis."))
        self.assertTrue(supported_sentence("Java services were built by me.", "Built Java services."))
        self.assertFalse(letters.framing("I am applying after working for ten banks.", "Bank Teller"))
        self.assertFalse(letters.framing("I would bring my successful record of marketing for banks.", "Bank Teller"))
        self.assertFalse(letters.framing("I build Java services.", "Build Java services."))
        self.assertFalse(letters.framing("My work with Java at BigBank sets me apart.", "Java at BigBank"))
        self.assertTrue(letters.framing("Making reporting easier for store managers drew me to this role.",
                                        "Prepare reporting for store managers."))
        self.assertTrue(letters.framing("That experience would help me verify fixes before a release.", "Java Developer"))
        self.assertFalse(letters.framing("I managed releases for the team.", "Manage releases for the team."))
        self.assertFalse(supported_sentence("I increased throughput by 45%.", "Increased throughput by 15%."))


CASES = [
    ("Junior Java Developer", "Internships", "Tested Java services.", "Fixed bugs in Java services.",
     "I tested Java services.", "I resolved bugs in Java services."),
    ("Software Engineer", "Experience", "Implemented invoice validation in Java.", "Reduced billing errors by 18%.",
     "I developed invoice validation using Java.", "I reduced billing errors by 18%."),
    ("Data Analyst", "Experience", "Created SQL queries.", "Prepared monthly reports in Excel.",
     "I wrote SQL queries.", "Using Excel, I prepared monthly reports."),
    ("Mechanical Engineer", "Experience", "Inspected pumps for leaks.", "Designed fixtures in AutoCAD.",
     "I inspected pumps for leaks.", "I designed fixtures in AutoCAD."),
    ("Office Coordinator", "Experience", "Scheduled patient appointments.", "Prepared weekly staff schedules.",
     "I scheduled patient appointments.", "I prepared weekly staff schedules."),
    ("Application Developer", "Projects", "Built a booking form using Java.", "Created SQL queries.",
     "I developed a booking form using Java.", "I wrote SQL queries."),
    ("Full Stack Developer", "Experience", "Created a dashboard using React.", "Built REST APIs using Spring Boot.",
     "I built a dashboard using React.", "I used Spring Boot to implement REST APIs."),
    ("Business Analyst", "Experience", "Gathered requirements for order tracking.", "Documented approval workflows.",
     "I collected requirements for order tracking.", "I documented approval workflows."),
]


def request_for(case):
    title, section, first, second, *_ = case
    heading = "Booking form | Java" if section == "Projects" else title + " | Example | 2025"
    return CoverLetterRequest(
        resume_text=f"Alex Example\nalex@example.org\n{section}\n{heading}\n- {first}\n- {second}",
        job_description=f"{title}\nResponsibilities include {first.lower()} {second}")


def answer(case, *extra):
    return letters.LetterDraft.model_validate({
        "opening": f"I am applying for the {case[0]} position.",
        "closing": "I would welcome a conversation about the role.",
        "sentences": [dict(paragraph=i, source=f"line.{i+3}", text=text)
                      for i, text in enumerate(case[4:], 1)] + list(extra)})


class LetterFlow(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, SUPABASE_SERVICE_KEY="offline", COVER_LETTER_EDITOR_MODE="live"))
        self.provider = self.enterContext(patch.object(letters.ai_gateway, "generate"))
        self.req = request_for(CASES[2])
        self.provider.return_value.data = answer(CASES[2])
        self.db, self.redis, self.charges = MagicMock(), FakeRedis(), []

        def rpc(_, args):
            if args["p_payload"]:
                self.charges.append(args["p_payload"])
                state = dict(status="saved", charged=1)
            elif self.charges:
                state = dict(status="cached", payload=self.charges[-1])
            else:
                state = dict(status="new")
            return SimpleNamespace(execute=lambda: SimpleNamespace(data=state))
        self.db.rpc.side_effect = rpc

    def report(self):
        return run_report(self.db, self.redis, "owner", "ai_coverletter", self.req, "action",
                          lambda: letters.generate_letter(self.req, "owner"))

    def test_eight_verified_document_exports(self):
        from docx import Document
        from io import BytesIO
        for case in CASES:
            with self.subTest(role=case[0]), telemetry.baseline("ai_coverletter") as stats:
                self.provider.return_value.data = answer(case)
                result = letters.generate_letter(request_for(case), "owner")
                self.assertEqual(result["mode"], "verified")
                self.assertTrue(result["complete"])
                word = Document(BytesIO(base64.b64decode(result["docx_base64"])))
                self.assertEqual([p.text for p in word.paragraphs][3:], letter_export.paragraphs(result["text"]))
                with pymupdf.open(stream=base64.b64decode(result["pdf_base64"]), filetype="pdf") as doc:
                    self.assertEqual(len(doc), 1)
                    text = normalize(doc[0].get_text())
                    for phrase in ("Alex Example", case[0], *case[4:], "Sincerely"):
                        self.assertIn(normalize(phrase), text)
                    self.assertIn("mailto:alex@example.org", [link["uri"] for link in doc[0].get_links()])
                payload = json.dumps(self.provider.call_args.kwargs["payload"])
                self.assertNotIn("Alex Example", payload)
                self.assertNotIn("alex@example.org", payload)
                self.assertEqual(stats.values["accepted_sentences"], 2)
                self.assertEqual(stats.values["verified_exports"], 1)
        self.assertEqual(self.provider.call_count, len(CASES))

    def test_recovery_invalid_id_and_malformed_item(self):
        draft = answer(CASES[2], {"paragraph": 2, "source": "fake", "text": "I led the payroll team."}, {})
        draft.sentences[1].text = "I prepared monthly payroll reports in Excel."
        self.provider.return_value.data = draft
        with telemetry.baseline("ai_coverletter") as stats:
            result = self.report()
        self.assertEqual(result["mode"], "assisted")
        self.assertTrue(result["complete"])
        self.assertEqual(result["charged_credits"], 0)
        self.assertEqual(stats.values["invalid_source_ids"], 1)
        self.assertEqual(stats.values["source_recoveries"], 1)
        self.assertIn("I wrote SQL queries.", result["text"])
        self.assertIn("I prepared monthly reports in Excel.", result["text"])
        self.assertNotIn("payroll", result["text"])
        self.assertTrue(self.report()["cached"])
        self.provider.assert_called_once()
        self.assertFalse(self.charges)

    def test_removed_clause_and_unused_rejection_leave_complete_free_letter(self):
        draft = answer(CASES[2], dict(source="invalid", paragraph=1, text="I managed 100 analysts."))
        draft.sentences[0].text = "I wrote SQL queries, increasing revenue by 75%."
        self.provider.return_value.data = draft
        with telemetry.baseline("ai_coverletter") as stats:
            letter = self.report()
        self.assertTrue(letter["complete"])
        self.assertEqual(letter["mode"], "assisted")
        self.assertEqual(letter["charged_credits"], 0)
        self.assertEqual(stats.values["rejected_letter_sentences"], 2)
        self.assertEqual(stats.values["retained_ai_sentences"], 2)
        self.assertEqual(stats.values["source_recoveries"], 1)
        self.assertNotIn("75%", letter["text"])
        self.assertNotIn("100 analysts", letter["text"])
        self.assertIn("I wrote SQL queries.", letter["text"])
        self.assertFalse(self.charges)
        self.provider.assert_called_once()

    def test_valid_letter_does_not_gain_a_redundant_example(self):
        self.req.job_description += "\nAlso use Kubernetes."
        self.provider.return_value.data = answer(
            CASES[2], dict(source="line.4", paragraph=2, text="I deployed Kubernetes clusters."))
        with telemetry.baseline("ai_coverletter") as stats:
            result = self.report()
        self.assertTrue(result["complete"])
        self.assertEqual(result["mode"], "assisted")
        self.assertEqual(stats.values["source_recoveries"], 0)
        self.assertEqual(result["text"].count("SQL"), 1)
        self.assertNotIn("Kubernetes", result["text"])
        self.assertFalse(self.charges)

    def test_sparse_evidence_needs_review(self):
        self.req.resume_text = self.req.resume_text.split("\n- Prepared")[0]
        self.provider.return_value.data.sentences.pop()
        result = self.report()
        self.assertEqual(result["mode"], "needs_review")
        self.assertFalse(result["complete"])
        self.assertFalse(self.charges)

    def test_one_detailed_example_with_a_job_connection_needs_no_padding(self):
        self.req.resume_text = self.req.resume_text.replace(
            "Created SQL queries.", "Created SQL queries for reporting on discrepancies between supplier invoices and warehouse receipts.")
        draft = answer(CASES[2], dict(paragraph=1, source="job",
                       text="That approach could help the team spot discrepancies in monthly reports earlier."))
        draft.opening = "The focus on reliable reporting drew me to the Data Analyst position."
        draft.sentences[0].text = "I wrote SQL queries to support reporting on discrepancies between supplier invoices and warehouse receipts."
        draft.sentences[1].text = "I led an international payroll department."
        self.provider.return_value.data = draft
        with telemetry.baseline("ai_coverletter") as stats:
            result = self.report()
        self.assertTrue(result["complete"])
        self.assertEqual(result["mode"], "assisted")
        self.assertEqual(stats.values["source_recoveries"], 0)
        self.assertEqual(stats.values["final_word_count"], len(result["text"].split()))
        self.assertIn(draft.opening, result["text"])
        self.assertNotIn("payroll", result["text"])
        self.assertNotIn("Excel", result["text"])
        self.assertFalse(self.charges)

    def test_multiple_recoveries_rechecked_and_free(self):
        draft = answer(CASES[2])
        draft.sentences[0].text = "I wrote SQL queries; I led a team of 50 analysts."
        draft.sentences[1].text = "I built a national payroll system."
        self.provider.return_value.data = draft
        with telemetry.baseline("ai_coverletter") as stats:
            result = self.report()
        self.assertEqual(stats.values["source_recoveries"], 2)
        self.assertEqual(result["mode"], "assisted")
        self.assertTrue(result["complete"])
        self.assertIn("I wrote SQL queries.", result["text"])
        self.assertIn("I prepared monthly reports in Excel.", result["text"])
        self.assertNotIn("50 analysts", result["text"])
        self.assertNotIn("payroll", result["text"])
        self.assertFalse(self.charges)
        self.provider.assert_called_once()

    def test_unverified_document_is_never_complete(self):
        with patch.object(letters, "export", return_value={"pdf_base64": "fixture", "docx_error": "failed"}):
            result = self.report()
        self.assertFalse(result["complete"])
        self.assertEqual(result["status"], "export_failed")
        self.assertFalse(self.charges)

    def test_all_rejected_and_outage_are_free(self):
        for failure in (None, 502, 503):
            with self.subTest(failure=failure), patch.object(letters, "export", return_value={"pdf_base64": "fixture"}):
                self.redis.flushall()
                self.provider.side_effect = HTTPException(failure) if failure else None
                for line in self.provider.return_value.data.sentences:
                    line.text = "I managed 120 clients at Contoso."
                result = self.report()
                self.assertEqual(result["mode"], "local")
                self.assertNotIn("Contoso", result["text"])
                self.assertIn("I created SQL queries.", result["text"])
                self.assertEqual(result["charged_credits"], 0)
        self.assertFalse(self.charges)
        self.assertEqual(self.provider.call_count, 3)

    def test_invalid_export_is_free(self):
        with pymupdf.open() as doc:
            doc.new_page().insert_text((35, 75), "Wrong candidate")
            with patch.object(letter_export.ResumeGenerator, "render_preview", return_value=("tex", doc.tobytes())):
                result = self.report()
        self.assertEqual(result["status"], "export_failed")
        self.assertFalse(self.charges)
        self.assertEqual(result["charged_credits"], 0)
        self.assertNotIn("pdf_base64", result)
        self.assertTrue(result["docx_base64"])
        self.assertEqual(result["export_error_code"], "text_mismatch")

    def test_failed_document_and_replay_log_failure_even_with_http_200(self):
        from fastapi.testclient import TestClient
        with patch.dict(os.environ, SUPABASE_URL="https://test.example.invalid", GOOGLE_API_KEYS="offline"), \
                patch("supabase.create_client"):
            from app import main
        self.enterContext(patch.dict(main.app.dependency_overrides, {
            main.verify_user_only: lambda: {"user_id": "owner"}}))
        self.enterContext(patch.object(main, "redis_client", self.redis))
        self.enterContext(patch.object(main, "supabase", self.db))
        logged = self.enterContext(patch.object(main, "log_generation"))
        with TestClient(main.app) as client, patch.object(
                letter_export.ResumeGenerator, "render_preview", side_effect=letter_export.PreviewError("missing_glyph")):
            for cached in (False, True):
                with self.assertLogs("uvicorn.error", level="INFO") as logs:
                    response = client.post("/api/ai/coverletter", json=self.req.model_dump())
                self.assertEqual(response.status_code, 200)
                result = response.json()["cover_letter"]
                self.assertEqual(result["cached"], cached)
                self.assertEqual(result["charged_credits"], 0)
                self.assertTrue(result["ticket"] and result["text"] and result["docx_base64"])
                self.assertEqual(logged.call_args.args[2], "failed")
                metrics = next(r.getMessage() for r in logs.records if r.getMessage().startswith("service_metrics "))
                self.assertEqual(json.loads(metrics.split(" ", 1)[1])["status"], "failed")
            retry = client.post("/api/ai/coverletter/export", json={
                "ticket": result["ticket"], "text": result["text"], "reviewed": True})
            self.assertEqual(retry.json()["cover_letter"]["status"], "export_failed")
        self.provider.assert_called_once()
        self.assertFalse(self.charges)

    def test_duplicate_and_edit(self):
        result = self.report()
        self.assertEqual(result["charged_credits"], 1)
        replay = self.report()
        self.assertTrue(replay["cached"])
        self.assertEqual(replay["charged_credits"], 0)
        self.assertEqual(replay["pdf_base64"], result["pdf_base64"])
        ticket = letter_export.attach_ticket(result, "owner")["ticket"]
        edit = letter_export.LetterRevision(ticket=ticket, reviewed=True,
                                            text=result["text"].replace("Sincerely,", "Kind regards,"))
        revised = letter_export.revise(edit, "owner")
        self.assertEqual(revised["charged_credits"], 0)
        with pymupdf.open(stream=base64.b64decode(revised["pdf_base64"]), filetype="pdf") as doc:
            self.assertIn("Kind regards,", doc[0].get_text())
        self.provider.assert_called_once()
        self.assertEqual(len(self.charges), 1)

    def test_editor_and_coursework(self):
        self.req.editor = True
        self.req.resume_text = "Alex Example\nEducation\nRelevant Coursework: Thermodynamics, Fluid Mechanics and Machine Design"
        self.provider.side_effect = HTTPException(503)
        result = letter_editor.compose(self.req, "owner")
        self.assertEqual(result["mode"], "local")
        self.assertIn("My coursework included Thermodynamics", result["text"])
        self.assertTrue(result["pdf_base64"])

    def test_missing_evidence(self):
        self.req.resume_text = "Alex Example\nSkills\nLanguages: Java, Python, SQL and JavaScript"
        with self.assertRaises(HTTPException) as error:
            self.report()
        self.assertEqual(error.exception.status_code, 422)
        self.provider.assert_not_called()
        self.assertFalse(self.charges)
