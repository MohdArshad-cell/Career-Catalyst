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
            self.assertNotIn("Privacy policy", str(prompt["job"]))
            self.assertNotIn("candidate@example.org", str(prompt))
            self.assertEqual(case.actions.count("verified_ready"), 1)


PAIRS = [
    ("Engineered a high-throughput booking engine sustaining 5,000+ TPS under peak concurrent load, "
     "utilizing Redis Distributed Locks and atomic Lua scripts to prevent inventory oversubscription.",
     "Built a high-throughput booking engine that sustained 5,000+ TPS at peak concurrency. "
     "Used Redis distributed locks and atomic Lua scripts to prevent overselling tickets."),
    ("Engineered distributed job allocation queues and rate-limiting workflows, optimizing LLM token "
     "consumption and cutting document turnaround latency by 40%.",
     "Reduced document turnaround latency 40% by building distributed job assignment queues "
     "and rate-limiting workflows, optimizing LLM token consumption."),
    ("Instrumented distributed metrics pipeline via Micrometer, Prometheus, and Grafana, monitoring "
     "lock contention times, p99 latency spikes, and system health in real time.",
     "Instrumented a distributed metrics pipeline using Grafana, Micrometer and Prometheus. "
     "Monitored system health, p99 latency spikes and lock contention times in real time."),
    ("Implemented a Write-Through Caching layer in Redis, serving real-time notification feeds "
     "at <5ms latency and mitigating 80% of repetitive read loads from MongoDB.",
     "Built a write-through caching layer in Redis. Served real-time notification feeds at "
     "under 5 ms latency and mitigated 80% of repetitive read loads from MongoDB."),
]
COMPLEX_SUMMARY = ("Backend Developer with hands-on experience in Java, Spring Boot, PostgreSQL and Redis. "
           "Cut document turnaround latency by 40%. Monitored system health, p99 latency spikes "
           "and lock contention times in real time. Implemented a write-through caching layer in Redis.")
COMPLEX_JOB = """Java Backend Developer
Required: Java, Spring Boot, Redis, REST APIs, PostgreSQL.
Responsibilities: Build distributed booking services and monitor p99 latency.
Preferred: Kafka and AWS."""
COMPLEX_RESUME = f"""Example Candidate
candidate@example.org | https://github.com/example
Summary
Backend Developer.
Skills
Languages: Python, Java
Frameworks: Spring Boot
Data: PostgreSQL, Redis, Apache Kafka
Experience
Backend Developer | Example Labs | Jan 2024 - Dec 2025
- {PAIRS[2][0]}
- Assisted with testing Java services.
Projects
Career Catalyst | Python
- {PAIRS[1][0]}
FlashTix Ticket Booking | Java, Spring Boot, Redis, PostgreSQL
- {PAIRS[0][0]}
StreamFlow | Java, Apache Kafka, Redis
- {PAIRS[3][0]}
- Responsible for building REST APIs, reducing latency by 15%.
Education
Bachelor of Technology | Example College, Bengaluru, India | 2025"""
COMPLEX_MIXED = {"summary": COMPLEX_SUMMARY + " Certified AWS architect.",
         "edits": [{"id": i, "text": PAIRS[j][1]} for i, j in [(0, 2), (2, 1), (3, 0), (4, 3)]] + [
             {"id": 1, "text": "Led testing of Java 17 services."},
             {"id": 5, "anchor": "Responsible for building REST APIs, reducing latency by 15%",
              "text": "Built REST APIs, reducing latency by 70%"}]}

class ComplexClaims(TestCase):
    def test_professional_rewrites_and_attribution(self):
        from app.services.tailor.validation import protect_bullet
        for i, (source, text) in enumerate(PAIRS):
            with self.subTest(bullet=i):
                proof = protect_bullet(source, "FlashTix Ticket Booking" if i == 0 else "")
                self.assertIsNone(edit_reason(source, text, protected=proof))
                self.assertGreater(improvement(source, text, {}), 0)
        self.assertIsNone(edit_reason(PAIRS[2][0],
            "Using Grafana, Micrometer and Prometheus, instrumented a distributed metrics pipeline. "
            "Monitored system health, lock contention times and p99 latency spikes in real time."))
        # The JD or another project cannot identify the inventory as tickets.
        self.assertIsNotNone(edit_reason(*PAIRS[0]))
        for i, old, new in [(0, "5,000+", "10,000+"), (0, "Redis", "AWS ElastiCache"),
                            (1, "40%", "70%"), (1, "Reduced", "Increased"), (3, "under 5 ms", "5 ms"),
                            (3, "80%", "40%"), (2, "Grafana", "AWS")]:
            original, rewritten = PAIRS[i]
            with self.subTest(change=new):
                proof = protect_bullet(original, "Ticket Booking")
                self.assertIn(old, rewritten)
                self.assertIsNotNone(edit_reason(original, rewritten.replace(old, new), protected=proof))

    def test_legacy_phrase_can_recover_protected_suffix(self):
        original = "Responsible for building Java services using Redis, sustaining 5,000+ TPS."
        data = generation.prepare(import_text("Projects\nEngine | Java\n- " + original), COMPLEX_JOB)
        proposal = generation.parse_proposal(json.dumps({"summary": "", "edits": [
            {"id": 0, "anchor": original, "text": "Built Java services using AWS, sustaining 5,000+ TPS."}]}))
        with telemetry.baseline("tailor") as stats:
            result = generation.apply_proposal(*data, proposal)
        self.assertEqual(stats.values["recovered_edits"], 1)
        self.assertEqual(result["resume"]["projects"][0]["descriptionPoints"],
                         ["Built Java services using Redis, sustaining 5,000+ TPS."])

    def test_summary_supported_independently(self):
        data = generation.prepare(import_text(COMPLEX_RESUME), COMPLEX_JOB)
        result = generation.apply_proposal(*data, generation.Proposal(
            summary=COMPLEX_SUMMARY, edits=[generation.Edit(id=1, text="Led a team of Java experts.")]))
        self.assertEqual(result["accepted_edits"], 0)
        self.assertEqual(result["resume"]["summary"], COMPLEX_SUMMARY)
        self.assertFalse(safe_summary(generation.resume_evidence(data[2]), "Senior Backend Developer with 8 years of experience."))
