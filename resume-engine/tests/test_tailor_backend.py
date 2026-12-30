"""Offline Java backend edits, including a real Tectonic download."""
import json
from unittest import TestCase

from app.services.tailor import generation, telemetry
from app.services.tailor.alignment import improvement
from app.services.tailor.ingest import import_text
from app.services.tailor.validation import edit_reason, safe_summary
from test_tailor_stability import workflow

JOB = """Java Backend Developer
Required: Java, Spring Boot, PostgreSQL, Redis, distributed locking and Apache Kafka.
Monitor p99 latency and build services. Preferred: AWS and Java 21.
Apply now
Privacy policy"""

RESUME = """Example Candidate
candidate@example.org | https://github.com/example
Summary
Software Developer.
Skills
Languages: Python, Java
Frameworks: Spring Boot
Data: PostgreSQL, Redis, Apache Kafka
Experience
Software Developer | Example Labs | Jan 2025 - Dec 2025
- Responsible for building Java services utilizing Redis.
- Responsible for monitoring p99 latency for checkout services.
- Implemented Redis caching, reducing database reads by 80%.
- Assisted with testing Spring Boot services.
Projects
Career Catalyst | Python
- Responsible for implementing LLM orchestration.
- Developed resume parsing tools.
FlashTix | Java, Spring Boot, PostgreSQL, Redis
- Responsible for implementing distributed locking utilizing Redis.
- Implemented checkout caching, reducing latency by 40%.
- Responsible for developing Java APIs with <5ms response latency.
StreamFlow | Java, Apache Kafka
- Responsible for building Apache Kafka pipelines processing 5,000+ TPS.
- Built Java consumers.
- Tested event processing.
Education
Bachelor of Technology | Example College, Bengaluru, India | 2025"""

SUMMARY = ("Software Developer with experience in Java, Spring Boot, PostgreSQL and Redis. "
           "Built Apache Kafka pipelines processing 5,000+ transactions per second. "
           "Reduced database reads by 80% by implementing Redis caching. "
           "Monitored 99th percentile latency for checkout services.")
CHANGES = [
    "Built Java services using Redis.",
    "Monitored 99th percentile latency for checkout services.",
    "Reduced database reads by 80% by implementing Redis caching.",
    "Led testing of Spring Boot services.",
    "Implemented large language model orchestration.",
    "Developed resume parsing tools on AWS.",
    "Implemented distributed locking using Redis.",
    "Cut latency by 40 percent by implementing checkout caching.",
    "Developed Java APIs with response latency under 5 milliseconds.",
    "Built Apache Kafka pipelines processing 5000+ transactions per second.",
    "Built Java 21 consumers.",
    "Tested event processing for 1 million users.",
]


class BackendResume(TestCase):
    def test_equivalence_and_hard_limits(self):
        for a, b in [("utilizing Redis", "using Redis"), ("5,000+ TPS", "5000+ transactions per second"),
                     ("<5ms", "<5 ms"), ("<5 ms", "under 5 milliseconds"),
                     ("LLM", "large language model"), ("p99 latency", "99th percentile latency"),
                     ("RBAC", "role-based access control"), ("JWT", "JSON Web Token"),
                     ("API", "application programming interface"), ("40 percent", "40%")]:
            for source, target in [(a, b), (b, a)]:
                with self.subTest(target=target):
                    original, rewritten = "Implemented " + source, "Implemented " + target
                    self.assertIsNone(edit_reason(original, rewritten))
                    self.assertEqual(improvement(original, rewritten, {}), 0)
        for a, b in [("<5ms", "5ms"), ("<5ms", ">5 ms"), ("<5ms", "<=5 ms"), ("40%", "40 ms"),
                     ("Java", "JavaScript"), ("Java", "Java 21"), ("p99 latency", "p95 latency"),
                     ("5,000+ TPS", "5,000 TPS"), ("Redis", "Redis on AWS"),
                     ("Reduced latency by 40%", "Increased latency by 40%")]:
            with self.subTest(target=b):
                self.assertIsNotNone(edit_reason(a, b))
        self.assertIsNone(edit_reason("Implemented Redis caching, reducing latency by 40%.",
                                      "Cut latency by 40% by implementing Redis caching."))
        self.assertIsNotNone(edit_reason("Implemented Redis caching, reducing latency by 40%.",
                                         "Cut costs by 40% by implementing Redis caching."))
        self.assertFalse(safe_summary("Built Java services.\nReduced database reads by 80%.",
                                      "Built Java services, reducing database reads by 80%."))

    def test_rejected_ai_is_free_and_explained(self):
        with workflow() as case, telemetry.baseline("tailor") as stats:
            case.request = case.request.model_copy(update={"resume_text": RESUME, "job_description": JOB})
            case.provider.return_value.text = json.dumps({
                "summary": "Senior AWS architect.", "edits": [{"id": 0, "text": "Led the AWS migration."}]})
            result = case.submit()
            self.assertIn(result["mode"], {"local_match", "original"})
            self.assertEqual(result["charged_credits"], 0)
            self.assertIn("No AI changes passed verification", result["warnings"][0])
            self.assertNotIn("AWS", case.read_pdf(result))
            self.assertEqual(case.actions, ["hold", "dispatch", "fail"])
            self.assertEqual(stats.fields["summary_rejection"], "evidence")
            self.assertEqual(case.provider.call_count, 1)

    def test_clause_recovery(self):
        before = "Responsible for building Java APIs, reducing latency by 40%."
        after = "Built Java APIs, reducing latency by 90%."
        self.assertEqual(generation.recover_clauses(before, after, {}),
                         "Built Java APIs, reducing latency by 40%.")

    def test_mixed_proposal_in_downloads(self):
        profile = import_text(RESUME)
        self.assertFalse(profile["warnings"])
        self.assertEqual(profile["resume"]["education"][0]["location"], "Bengaluru, India")
        with workflow() as case, telemetry.baseline("tailor") as stats:
            case.request = case.request.model_copy(update={"resume_text": RESUME, "job_description": JOB})
            case.provider.return_value.text = json.dumps({
                "summary": SUMMARY, "edits": [{"id": i, "text": text} for i, text in enumerate(CHANGES)]})
            result = case.submit()
            self.assertEqual(result.get("accepted_edits"), 8, stats.values)
            self.assertTrue(result["summary_accepted"], stats.fields)
            self.assertEqual(result["charged_credits"], 3)
            self.assertEqual(stats.values["unsupported_edits"], 4)
            pdf = case.read_pdf(result)
            doc = case.read_word(case.submit(job_id=result["job_id"], export_format="docx"))
            for content in (pdf, doc):
                self.assertLess(content.index("Skills"), content.index("Example Labs"))
                for project in ("FlashTix", "StreamFlow"):
                    self.assertLess(content.index(project), content.index("Career Catalyst"))
                for index in (0, 1, 2, 4, 6, 7, 8, 9):
                    self.assertIn(CHANGES[index], content)
                for original in ("Assisted with testing", "Developed resume parsing tools.",
                                 "Built Java consumers.", "Tested event processing."):
                    self.assertIn(original, content)
                self.assertNotIn("AWS", content)
                self.assertNotIn("Java 21", content)
            self.assertEqual(case.provider.call_count, 1)
            prompt = json.loads(case.provider.call_args.kwargs["contents"])
            self.assertNotIn("Privacy policy", prompt["job"])
            self.assertNotIn("candidate@example.org", str(prompt))
            self.assertEqual(case.actions.count("verified_ready"), 1)
