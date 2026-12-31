"""Offline letter exports, including the actual cached Tectonic executable."""
import json
import os
from base64 import b64decode
from io import BytesIO
from unittest import TestCase
from unittest.mock import patch

import pymupdf
from docx import Document
from fastapi import HTTPException

from app.generator import PreviewError
from app.services import letter_export as letter
from app.services.tailor import telemetry


BODY = """Dear Hiring Manager,

I’m applying for the Senior Software Engineer for Business Intelligence and Analytics position at García & O’Neil International Engineering and Technology Services.

I cut costs by 30% ($2,500) using project_x and QA #3. My team's “first-class” staff built efficient office tools — creating 12–15 reports a day.

I worked with C++, C# and .NET to connect services.

I would welcome a conversation about the position.

Sincerely,
Renée García"""


class LetterExports(TestCase):
    def setUp(self):
        self.header = letter.letter_header(dict(
            name="Renée García", email="alex_qa+dev@example.org", phone="+91 99999 88888",
            address="Sector 16, New Delhi, India", linkedin="https://www.linkedin.com/in/example-dev/",
            github="github.com/example-dev", portfolio_url="example.org/work?ref=cv&role=C%23#foo"))

    def check_word(self, result, text):
        doc = Document(BytesIO(b64decode(result["docx_base64"])))
        lines = [p.text for p in doc.paragraphs]
        self.assertEqual(lines[0], self.header["name"])
        self.assertEqual(lines[2:], [self.header["date"], *letter.paragraphs(text)])
        self.assertEqual([h.url for p in doc.paragraphs for h in p.hyperlinks],
                         [item["url"] for item in self.header["contacts"] if item["url"]])

    def test_special_characters_and_links(self):
        with telemetry.baseline("letter_export") as stats:
            result = letter.export(self.header, BODY)
        self.assertEqual(stats.values["export_attempts"], 1)
        self.assertEqual(stats.fields["export_error_code"], "none")
        self.assertEqual(stats.fields["text_verification_status"], "passed")
        self.assertEqual(stats.fields["link_verification_status"], "passed")
        self.check_word(result, BODY)
        with pymupdf.open(stream=b64decode(result["pdf_base64"]), filetype="pdf") as doc:
            self.assertEqual(len(doc), 1)
            self.assertIn(" ".join(BODY.split()), " ".join(doc[0].get_text().split()))
            self.assertEqual([l["uri"] for l in doc[0].get_links()],
                             [c["url"] for c in self.header["contacts"] if c["url"]])
            changed = dict(**self.header, paragraphs=letter.paragraphs(BODY))
            changed["contacts"][-1]["url"] = "https://example.org/wrong"
            with self.assertRaisesRegex(PreviewError, "link_mismatch"):
                letter.verify_links(doc[0], changed)

    def test_long_email(self):
        email = "example." + "a" * 53 + "@" + "b" * 50 + ".org"
        self.header["contacts"][0] = dict(label=email, url="mailto:" + email)
        result = letter.export(self.header, BODY)
        self.assertIn("pdf_base64", result.keys(), result.get("export_error_code"))
        self.check_word(result, BODY)

    def test_compact_then_too_long(self):
        for size in (10, 14):
            text = "Dear Hiring Manager,\n\n" + "\n\n".join(
                [("I developed software to manage orders and support the team. " * size).strip()] * 5
            ) + "\n\nSincerely,\nRenée García"
            with self.subTest(size=size), telemetry.baseline("letter_export") as stats:
                result = letter.export(self.header, text)
                self.assertEqual(stats.values["export_attempts"], 2)
                self.assertTrue(stats.fields["overflow_detected"])
                self.check_word(result, text)
                if size == 10:
                    self.assertEqual(stats.fields["pdf_page_count"], 1)
                    with pymupdf.open(stream=b64decode(result["pdf_base64"]), filetype="pdf") as doc:
                        self.assertIn(" ".join(text.split()), " ".join(doc[0].get_text().split()))
                else:
                    self.assertEqual(result["export_error_code"], "too_long")
                    self.assertNotIn("pdf_base64", result)

    def test_text_equivalents_and_strict_facts(self):
        lines = letter.paragraphs(BODY)
        data = dict(**self.header, paragraphs=lines)
        actual = "\n".join([self.header["name"], " · ".join(c["label"] for c in self.header["contacts"]),
                            self.header["date"], *lines])
        equivalent = (actual.replace("office", "oﬃce").replace("’", "'").replace("first-class", "first-\nclass")
                      .replace("efficient", "effi-\ncient").replace("García", "Garci\u0301a"))
        letter.verify_text(equivalent, data)
        for old, new in [("30%", "31%"), ("C++", "C"), ("C#", "C"), ("$2,500", "2,500"),
                         ("first-class", "firstclass"), ("Sincerely,", ""), ("alex_qa", "alexqa")]:
            with self.subTest(old=old), self.assertRaisesRegex(PreviewError, "text_mismatch"):
                letter.verify_text(actual.replace(old, new), data)
        with self.assertRaisesRegex(PreviewError, "text_mismatch"):
            letter.verify_text(actual.replace(lines[2], lines[3]), data)

    def test_pdf_failure_diagnostics_do_not_expose_content(self):
        for code in ("compiler_unavailable", "compiler_timeout", "compilation_failed", "missing_glyph",
                     "cache_incomplete", "font_unavailable", "invalid_pdf"):
            with self.subTest(code=code), self.assertLogs("uvicorn.error", level="INFO") as logs, patch.object(
                    letter.ResumeGenerator, "render_preview", side_effect=PreviewError(code)):
                with letter.export_metrics("letter_export"):
                    result = letter.export(self.header, BODY)
                self.assertEqual(result["export_error_code"], code)
                self.assertNotIn("pdf_base64", result)
                self.check_word(result, BODY)
                self.assertNotIn("alex_qa", str(logs.output))
                self.assertNotIn("García", str(logs.output))
                report = json.loads(logs.records[-1].getMessage().split(" ", 1)[1])
                self.assertEqual(report["status"], "failed")
                self.assertEqual(report["compiler_status"], code)
                self.assertEqual(report["export_attempts"], 1)
                self.assertEqual(report["credit_delta"], 0)
                self.assertEqual(report["compiler_timeout"], code == "compiler_timeout")
                self.assertEqual(report["missing_glyph_detected"], code == "missing_glyph")

    def test_text_mismatch_location(self):
        data = dict(**self.header, paragraphs=letter.paragraphs(BODY))
        raw = "\n".join([self.header["name"], " | ".join(c["label"] for c in self.header["contacts"]),
                         self.header["date"], *data["paragraphs"]])
        with telemetry.baseline("letter_export") as stats, self.assertRaises(PreviewError):
            letter.verify_text(raw.replace("30%", "32%"), data)
        self.assertEqual(stats.fields["mismatch_field"], "body")
        self.assertEqual(stats.fields["mismatch_paragraph_index"], 3)

    def test_word_failure_preserves_pdf(self):
        with patch.object(letter, "word_export", side_effect=ValueError()), telemetry.baseline("letter_export") as stats:
            result = letter.export(self.header, BODY)
        self.assertTrue(result["pdf_base64"])
        self.assertNotIn("docx_base64", result)
        self.assertEqual(stats.fields["export_error_code"], "docx_export_failed")

    def test_ticket_retry_without_ai(self):
        with patch.dict(os.environ, SUPABASE_SERVICE_KEY="offline-only"):
            ticket = letter.attach_ticket({"header": self.header}, "owner")["ticket"]
            request = letter.LetterRevision(ticket=ticket, reviewed=True, text=BODY)
            with self.assertRaises(HTTPException) as error:
                letter.revise(request, "other")
            self.assertEqual(error.exception.status_code, 409)
            with patch.object(letter.ResumeGenerator, "render_preview", side_effect=PreviewError("compiler_timeout")):
                failed = letter.revise(request, "owner")
            self.check_word(failed, BODY)
            self.assertEqual(failed["status"], "export_failed")
            self.assertEqual(failed["charged_credits"], 0)
            amended = BODY.replace("Sincerely,", "Best regards,")
            with telemetry.baseline("letter_export") as stats:
                result = letter.revise(request.model_copy(update={"text": amended}), "owner")
            self.assertEqual(stats.values["provider_attempts"], 0)
            self.assertEqual(result["charged_credits"], 0)
            self.check_word(result, amended)
            with pymupdf.open(stream=b64decode(result["pdf_base64"]), filetype="pdf") as doc:
                self.assertIn("Best regards,", doc[0].get_text())
