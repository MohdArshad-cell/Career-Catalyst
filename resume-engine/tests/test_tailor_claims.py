"""Synthetic, offline checks for the claim constraints and the delivered document."""
import base64
from hashlib import sha256
import json
from types import SimpleNamespace
from unittest import TestCase

import httpx
import pymupdf
from postgrest import SyncPostgrestClient

from app.services.tailor import generation as g, telemetry
from app.services.tailor.ingest import import_text, PARSER_VERSION
from app.services.tailor.profile import get_profile, ProfileConflict, ProfileNotFound
from app.services.tailor.validation import edit_reason, safe_summary
from explain_tailor import explain
from test_tailor_stability import workflow


PAIRS = [
    ("Architected an event-driven payment engine processing 10,000+ RPS, enforcing strict append-only "
     "double-entry bookkeeping schemas to eliminate balance tampering and ensure immutable auditability.",
     "Architected an event-driven payment engine that processes 10,000+ requests per second. "
     "Enforced strict append-only double-entry bookkeeping schemas to prevent balance tampering "
     "and ensure immutable auditability."),
    ("Engineered a distributed ticketing platform handling 5,000+ RPS without overselling anomalies, "
     "utilizing atomic Redis Lua scripts for rapid in-memory seat allocation and state management.",
     "Built a distributed ticketing platform that handles 5,000+ requests per second without overselling. "
     "Used atomic Redis Lua scripts for in-memory seat allocation and state management."),
    ("Integrated an embedded XGBoost fraud model via Java ONNX Runtime, achieving sub-15ms inference "
     "latency by executing in-memory feature scoring and bypassing remote network hops.",
     "Integrated an embedded XGBoost fraud model using Java ONNX Runtime. Achieved inference latency "
     "under 15 milliseconds by scoring features in memory and bypassing remote network hops."),
    ("Implemented a Redis Write-Through Caching layer to serve high-frequency notification reads "
     "at sub-5ms latency, offloading 70%+ read IOPS from the underlying MongoDB database.",
     "Built a Redis write-through caching layer to serve high-frequency notification reads with "
     "latency under 5 milliseconds. Offloaded 70%+ read IOPS from MongoDB."),
    ("Engineered automated document generation workflows and asynchronous worker handlers, cutting "
     "end-to-end client delivery turnaround time by 40% across high-volume production requests.",
     "Reduced end-to-end client delivery turnaround time by 40% across high-volume production requests "
     "by building automated document generation workflows and asynchronous worker handlers."),
]
SUMMARY = ("Backend Engineer specializing in Java, Spring Boot, PostgreSQL and Redis. "
           "Architected an event-driven payment engine that processes 10,000+ requests per second "
           "and built distributed microservices for payment processing. "
           "Achieved inference latency under 15 milliseconds.")
JD = """Java Backend Developer
Required: Java, Spring Boot, PostgreSQL and REST APIs.
Build distributed microservices for payment processing using Redis.
Responsibilities: monitor latency and optimize database performance.
Preferred: Kafka, SQL, JavaScript, SQL, SQL, SQL, SQL."""
CAMPUS = "Example Northern Institute Of Technology"
RESUME = f"""Example Candidate
candidate@example.org | https://github.com/example
Summary
Backend Engineer.
Skills
Languages: SQL, Python, Java
Frameworks: Spring Boot, REST APIs
Data: Apache Kafka, PostgreSQL, Redis
Experience
Backend Engineer | Example Software | Jan 2025 - Dec 2025
- Assisted with testing Java services.
- Maintained REST APIs using Spring Boot.
- Reviewed database queries with the platform team.
Projects
Career Catalyst | Python
- {PAIRS[4][0]}
- Documented document processing workflows.
StreamFlow | Java, Apache Kafka, Redis
- {PAIRS[3][0]}
- Tested event consumers using Java.
FlashTix | Java, Spring Boot, Redis
- {PAIRS[1][0]}
- Monitored ticket reservations.
SentinelLedger | Java, Spring Boot, Redis, PostgreSQL
- {PAIRS[0][0]}
- {PAIRS[2][0]}
- Built distributed microservices for payment processing.
Education
{CAMPUS}
Lucknow, India
Bachelor of Technology
2025"""
RESPONSE = dict(summary=SUMMARY + " Certified AWS architect.",
                edits=[dict(id=i, text=PAIRS[n][1]) for i, n in [(3,4),(5,3),(7,1),(9,0),(10,2)]] + [
                    dict(id=0, text="Independently led testing of Java 17 services."),
                    dict(id=8, text="Monitored ticket reservations at 10,000+ RPS.")])

class Evidence(TestCase):
    def test_complete_rewrites(self):
        for original, rewritten in PAIRS:
            with self.subTest(source=original):
                self.assertEqual(explain(original, rewritten)["stage"], "verified")

    def test_purpose_and_metric_dimensions(self):
        self.assertIsNone(edit_reason("Developed a tool for processing invoices.",
                                      "Built a tool to process invoices."))
        self.assertIsNotNone(edit_reason("Built a tool for processing invoices.",
                                         "Built a tool to approve invoices."))
        for quantity in ["5,000+", "10,000+"]:
            self.assertIsNone(edit_reason(f"Processed {quantity} RPS.",
                                          f"Processed {quantity.replace(',', '')} requests per second."))
        for quantity in [5, 15]:
            self.assertIsNone(edit_reason(f"Achieved sub-{quantity}ms latency.",
                                          f"Achieved latency under {quantity} milliseconds."))

    def test_other_professions(self):
        for action, active, task, outcome in [
            ("building", "Built", "ETL pipelines using Python", "reducing ingestion latency by 24%"),
            ("training", "Trained", "classification models using PyTorch", "increasing accuracy by 4%"),
            ("reconciling", "Reconciled", "monthly accounts", "reducing errors by 12%"),
            ("inspecting", "Inspected", "hydraulic pumps", "reducing downtime by 20%"),
            ("coordinating", "Coordinated", "site inspections", "cutting delays by 2 days"),
            ("monitoring", "Monitored", "patient vitals", "reducing response time by 5 minutes"),
            ("automating", "Automated", "invoice approvals", "cutting processing time by 30%"),
        ]:
            source = f"Responsible for {action} {task}, {outcome}."
            verb, rest = outcome.split(" ", 1)
            past = {"reducing": "Reduced", "cutting": "Cut", "increasing": "Increased"}[verb]
            rewrite = f"{active} {task}. {past} {rest}."
            with self.subTest(task=task):
                self.assertIsNone(edit_reason(source, rewrite))
                self.assertIsNotNone(edit_reason(source, rewrite.replace(rest, "expenses by 98%")))

    def test_rejected_facts(self):
        for i, before, after in [
            (1, "5,000+", "10,000+"), (1, "5,000+", "5000"),
            (1, "requests per second", "transactions per second"),
            (1, "without overselling", "with overselling"),
            (3, "under 5 milliseconds", "5 ms"), (2, "under 15 milliseconds", "under 10 ms"),
            (3, "70%+", "70%"), (4, "40%", "80%"), (4, "Reduced", "Increased"),
            (2, "Java", "Java 17"), (2, "Java", "JavaScript"),
            (2, "Java", "Java and Spring Security"), (3, "Redis", "AWS ElastiCache"),
        ]:
            original, text = PAIRS[i]
            with self.subTest(change=after):
                self.assertIn(before, text)
                self.assertIsNotNone(edit_reason(original, text.replace(before, after)))
        self.assertIsNotNone(edit_reason("Assisted with payroll.", "Independently led payroll."))
        self.assertIsNotNone(edit_reason("Measured 40% improvement.", "Measured 40% deterioration."))
        _, _, data = g.prepare(import_text(RESUME), JD)
        evidence = g.resume_evidence(data)
        self.assertTrue(safe_summary(evidence, "Backend Engineer."))
        self.assertTrue(safe_summary(evidence, SUMMARY))
        for unsupported in ("Certified accountant.", "Backend Engineer with 8 years of experience.",
                            "Built a ticketing platform processing 10,000+ requests per second."):
            self.assertFalse(safe_summary(evidence, unsupported))

    def test_local_summary_free_and_unique_evidence_preserved(self):
        profile = import_text(RESUME.replace("Backend Engineer.", "Backend Engineer. Won first place in 2024."))
        doc = g.local_match(profile, JD)
        self.assertIn("Won first place in 2024.", doc["resume"]["summary"])
        self.assertIn("Java", doc["resume"]["summary"])
        self.assertFalse(g.safe_to_replace_summary("Won first place in 2024.", SUMMARY, []))
        self.assertTrue(g.safe_to_replace_summary("Processed 10,000+ RPS.", SUMMARY, [PAIRS[0][0]]))
        with workflow() as case, telemetry.baseline("tailor") as stats:
            case.request = case.request.model_copy(update={"resume_text": RESUME, "job_description": JD})
            case.provider.return_value.text = json.dumps({"summary": "Certified AWS architect.", "edits": []})
            result = case.submit()
            self.assertEqual((result["mode"], result["charged_credits"]), ("local_match", 0))
            self.assertEqual(stats.fields["summary_source"], "local")
            self.assertEqual(stats.values["summary_accepted"], 0)

    def test_recover_across_changed_sentence_break(self):
        self.assertEqual(g.recover_clauses("Responsible for building Java APIs, reducing latency by 15%.",
                                           "Built Java APIs. Reduced latency by 90%.", {}),
                         "Built Java APIs, reducing latency by 15%.")

    def test_single_vault_read_and_revision(self):
        profile = dict(source_version=1, revision=4, parser_version=PARSER_VERSION, warnings=[],
                       profile={"resume": {}}, content_digest=sha256(RESUME.encode()).hexdigest())
        saved = dict(id="a", resume_name="example", resume_text=RESUME,
                     tailor_source_version=1, resume_profiles=[profile])
        calls = []

        def respond(request):
            params = request.url.params
            calls.append(params)
            return httpx.Response(200, json=[saved] if params["user_id"] == "eq.owner" else [])

        with httpx.Client(base_url="https://offline.invalid",
                          transport=httpx.MockTransport(respond)) as client:
            db = SyncPostgrestClient("https://offline.invalid", http_client=client)
            self.assertEqual(get_profile(db, "owner", "a", 4)["revision"], 4)
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]["resume_profiles.owner_id"], "eq.owner")
            self.assertEqual(calls[0]["resume_profiles.order"], "revision.desc")
            self.assertEqual(calls[0]["resume_profiles.limit"], "1")
            with self.assertRaises(ProfileConflict):
                get_profile(db, "owner", "a", 3)
            with self.assertRaises(ProfileNotFound):
                get_profile(db, "other", "a", 4)

    def test_education_and_download(self):
        for text in [RESUME, RESUME.replace(CAMPUS + "\nLucknow", CAMPUS + " Lucknow")]:
            education = import_text(text)["resume"]["education"][0]
            self.assertEqual((education["institution"], education["location"]), (CAMPUS, "Lucknow, India"))
        with (workflow() as case, self.assertLogs("uvicorn.error", level="INFO") as logs,
                telemetry.baseline("tailor") as stats):
            case.request = case.request.model_copy(update={"resume_text": RESUME, "job_description": JD})
            case.provider.return_value.text = json.dumps(RESPONSE)
            result = case.submit()
            payload = json.loads(case.provider.call_args.kwargs["contents"])
            self.assertNotIn("candidate@example.org", str(payload))
            self.assertNotIn("Example Software", str(payload))
            point = next(row for project in payload["projects"] for row in project["points"] if row[0] == 9)
            self.assertIn("10000+ rps", point[2])
            self.assertEqual((stats.values["accepted_edits"], stats.values["rejected_edits"]), (5, 2))
            self.assertEqual(stats.fields["summary_source"], "gemini")
            self.assertEqual(len(stats.fields["edit_decisions"]), 7)
            self.assertEqual(result["charged_credits"], 3)
            content = case.read_pdf(result)
            self.assertIn(SUMMARY, content)
            for _, text in PAIRS:
                self.assertIn(text, content)
            self.assertNotIn("AWS", content)
            self.assertIn("Assisted with testing Java services.", content)
            self.assertIn("Monitored ticket reservations.", content)
            self.assertIn("Java, SQL, Python", content)
            self.assertLess(content.index("SentinelLedger"), content.index("StreamFlow"))
            with pymupdf.open(stream=base64.b64decode(result["pdf_base64"]), filetype="pdf") as pdf:
                self.assertEqual(len(pdf), 1)
                self.assertLess(pdf[0].search_for(CAMPUS)[0].x1, pdf[0].search_for("Lucknow")[0].x0)
            self.assertEqual(case.submit()["charged_credits"], 0)
            self.assertEqual(case.provider.call_count, 1)
        for private in ("Example Candidate", "SentinelLedger", "10,000", "candidate@example.org"):
            self.assertNotIn(private, str(logs.output))
