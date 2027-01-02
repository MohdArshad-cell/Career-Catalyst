"""Production JD regression fixtures. Model responses are simulated, exports are real."""
import json
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi import HTTPException

from app.models import CoverLetterRequest
from app.services import cover_letter_service as letters
from app.services.ai_gateway import gateway
from app.services.review_results import report_key
from app.services.tailor import generation, service
from app.services.tailor.ingest import import_text
from app.services.tailor.job_context import job_brief
from app.services.tailor.profile import ProfileConflict
from test_tailor_stability import workflow


BREZQ = """## About the job

**Job Title: Java Developer**

**Company: BrezQ Inc.**

**Workplace Type: Remote**

**Key Responsibilities**

- Develop Spring Boot services.
- Implement RESTful APIs.

**Required Skills & Qualifications**

- Java 17
- Spring Framework
- PostgreSQL
- JUnit
- Mockito

**Preferred Skills**

- Docker
- Kafka
- Redis"""

CORPAY = """## About the job

**Your role**

Java Associate Software Engineer

**What You'll Be Doing**

**Roles & Responsibilities**

- Provide technical support for customer onboarding.
- Investigate application issues.
- Develop and maintain Java components.
- Assist with API and ERP integrations.
- Prepare and execute unit tests.

**Qualifications & Skills**

- Bachelor's degree in Information Technology.
- 0-1 years of relevant experience.
- Java and Spring Framework.
- PostgreSQL or MySQL.
- RESTful and SOAP web services.
- Financial technology integration experience is preferred.

**About Corpay**

Corpay is a global technology organization providing commercial
payment solutions.

**Equal Opportunity Employer**

**Candidate Privacy Notice**

**Use of Artificial Intelligence in Hiring**"""

SOURCE = """Alex Example
alex@example.org | https://github.com/example
Summary
Backend developer building Java applications and testing performance.
Skills
Languages: Java 17, Python
Frameworks: Spring Boot, REST APIs, FastAPI
Databases: PostgreSQL, Redis
Messaging: Apache Kafka
Testing: JUnit, Mockito
Tools: Git, Maven, Docker
Projects
StreamFlow | Java 17, Spring Boot, Kafka, PostgreSQL
- Developed a Kafka event processing service to store transaction records in PostgreSQL.
- Worked with a five-member team to batch database writes and reduce processing latency by 40% in benchmarks.
- Developed a load test that measured 5,000+ TPS for the Kafka service.
FlashTix | Java 17, Spring Boot, Redis
- Developed REST APIs to check seat availability for ticket reservations.
- Developed Redis caching for repeated availability requests and reduced repetitive database reads by 80%.
- Worked on benchmark tests that recorded <5ms retrieval latency for cached seat availability.
Document Queue | Python, FastAPI
- Automated document intake and validation for application forms in Python using FastAPI.
Education
Bachelor of Science in Information Technology | Example University | 2026"""

RESPONSE = {
    "summary": "Java backend developer building REST APIs and event processing services with Spring Boot. "
               "Collaborated with a five-member team to reduce processing latency by 40% in benchmarks. "
               "Used Redis to limit repeated database queries and measured how caching affected retrieval times for seat availability.",
    "edits": [
        {"id": 0, "text": "Built a Java service with Spring Boot to process transaction events from Kafka and store the resulting records in PostgreSQL."},
        {"id": 1, "text": "Collaborated with a five-member team to batch PostgreSQL writes, cutting processing latency by 40% in benchmarks."},
        {"id": 2, "text": "Measured throughput of 5,000+ TPS in load tests of the Kafka event processing service."},
        {"id": 3, "text": "Created REST APIs in Spring Boot to check seat availability during ticket reservations."},
        {"id": 4, "text": "Cut repetitive database reads by 80% with Redis caching for recurring seat availability requests."},
        {"id": 5, "text": "Recorded <5ms retrieval latency for cached seat availability in benchmark tests."},
        {"id": 6, "text": "Automated intake and validation of application documents with Python and FastAPI."},
    ],
    "skills": [],
}
LETTER = {
    "opening": "The Java Associate Software Engineer role at Corpay interests me because it combines Java development "
               "with investigating application issues. My work with Spring Boot, REST APIs and PostgreSQL has taught me "
               "how to trace a request through a service and measure the effect of changes.",
    "body_paragraphs": [
        "On StreamFlow, I worked with a five-member team to batch PostgreSQL writes for a Kafka event processing "
        "service. In benchmarks, processing latency fell by 40%. My load test measured throughput of 5,000+ TPS. "
        "That experience would help me investigate where delays arise when payment applications exchange data.",
        "FlashTix gave me a different problem to solve. Repeated checks for available seats sent the same queries "
        "to the database. I cached availability data in Redis, reducing repetitive database reads by 80%. "
        "Benchmarks recorded retrieval latency of <5ms for cached results. Working on the REST APIs behind those "
        "checks gave me a practical starting point for learning how Corpay integrates customer systems.",
    ],
    "closing": "I would welcome a conversation about how I could contribute to your Java components and help "
               "investigate issues during customer onboarding. I am particularly interested in how your team tests "
               "the movement of commercial payment data between applications and diagnoses discrepancies across those systems.",
}


METRICS = ("5,000+ TPS", "five-member", "40%", "<5ms", "80%")


class VacancyParsing(TestCase):
    def test_brezq(self):
        job = job_brief(BREZQ)
        self.assertEqual([job[k] for k in ("role", "company", "workplace_type")],
                         ["Java Developer", "BrezQ Inc.", "Remote"])
        self.assertEqual([len(job[k]) for k in ("duties", "required", "preferred")], [2, 5, 3])

    def test_corpay_formats(self):
        for text in (CORPAY, CORPAY.replace("&", "&amp;").replace(" ", "&#x20;").replace("\n", "<br/>"),
                     CORPAY.replace("\n", "\\n"), CORPAY.replace("\n", "\\\r\n"),
                     CORPAY.replace("\n", "\\r\\n").replace("- ", "• ")):
            with self.subTest(prefix=text[:50]):
                job = job_brief(text)
                self.assertEqual((job["role"], job["company"], job["experience"]),
                                 ("Java Associate Software Engineer", "Corpay", "0-1 years"))
                self.assertEqual((len(job["duties"]), len(job["required"]), len(job["preferred"])), (5, 5, 1))
                self.assertIn("commercial payment solutions", " ".join(job["business"]))
                self.assertNotRegex(str(job), "Opportunity Employer|Candidate Privacy|Artificial Intelligence")
                self.assertIn("SOAP", job["technologies"])

    def test_notices_versus_job_duties(self):
        job = job_brief("""About the job
Your Position:
Compensation Analyst
Employment type: Full-time
Company: Northshore Group
Recruitment agency notice
We do not accept unsolicited resumes.
What You Will Do
1. Design compensation policies for security teams.
2. Audit background screening and privacy controls.
3. Evaluate compliance with privacy regulations.
Key Attributes of the Ideal Candidate
- Clear communication
Minimum Requirements
4+ years of relevant experience
Technical Requirements
• Privacy compliance
What You'll Bring
• Privacy compliance
Candidate Privacy Notice
Applicants have a legal right to request deletion.
AI Disclosure
We may use AI in hiring.
Cookie notice
Accept cookies""")
        self.assertEqual(job["employment_type"], "Full-time")
        self.assertEqual(job["role"], "Compensation Analyst")
        self.assertEqual(job["attributes"], ["Clear communication"])
        self.assertEqual(len(job["duties"]), 3)
        self.assertEqual(job["required"].count("Privacy compliance"), 1)
        self.assertNotRegex(str(job), "unsolicited|Applicants|hiring|cookies")

    def test_business_and_punctuation(self):
        job = job_brief("""Position Title: Senior Engineer
Harbor is a software company providing logistics services.
Qualifications &amp; Skills
- C++, C#, .NET, Node.js, CI/CD, Java 8/11/17
- 99.9% availability and <5ms response time
Desirable Skills
Docker""")
        self.assertEqual(job["company"], "Harbor")
        self.assertIn("99.9% availability and <5ms response time", job["required"])
        for term in ("C++", "C#", ".NET", "Node.js", "CI/CD", "Java 8/11/17"):
            self.assertIn(term, job["technologies"])
        for heading in ("About the role", "About Our Technology", "About Customer Experience",
                        "About Us", "About Your Team", "Our client is a software company."):
            self.assertNotIn("company", job_brief(heading))


class OriginalEvidence(TestCase):
    def test_professions(self):
        for role, entry, fact in (
            ("Software Engineer", "Queue | Python, FastAPI", "Automated intake of 1,000+ forms with FastAPI."),
            ("Data Scientist", "Forecast | Python", "Evaluated demand forecasts on 2,400 held-out samples."),
            ("Mechanical Engineer", "Housing | SolidWorks", "Simulated a 500 N load on an aluminium bracket."),
            ("Business Analyst", "Reporting | Power BI", "Reduced weekly reporting time by 3 hours."),
            ("Customer Support Specialist", "Service Desk", "Resolved 60 customer tickets per week."),
            ("Research Associate", "Lab study", "Compared results across 6 experimental conditions."),
            ("Graduate Trainee", "Final year project", "Built a prototype with 3 classmates.")):
            with self.subTest(role=role):
                source = "Alex Example\nProjects\n" + entry + "\n- " + fact
                job = "Role: " + role + "\nWhat You'll Bring\n" + fact
                _, _, data = generation.prepare(import_text(source), job)
                with patch.object(generation.ai_gateway, "generate") as provider:
                    generation.generate(data, None, "owner", None)
                payload = provider.call_args.kwargs["payload"]
                self.assertEqual(payload.pop("job")["role"], role)
                self.assertIn(fact, str(payload))
                self.assertNotIn("Alex Example", str(payload))
                evidence = letters.read_resume(source, letter_context=True)
                self.assertIn(fact, str(letters.ranked_examples(evidence, job)))

    def test_raw_noneditable_measurement_is_context(self):
        profile = import_text(SOURCE)
        profile["warnings"] = ["Review layout"]
        profile["source"] += "\nAchievements\nThroughput: 15,000 records per minute"
        _, _, data = generation.prepare(profile, CORPAY)
        with patch.object(generation.ai_gateway, "generate") as provider:
            generation.generate(data, None, "owner", None)
        payload = provider.call_args.kwargs["payload"]
        self.assertIn("15,000 records per minute", str(payload["context_only"]))
        self.assertNotIn("alex@example.org", str(payload))

    def test_wrong_job_user_source_and_vacancy_fail_before_generation(self):
        with workflow() as env:
            env.provider.return_value.text = json.dumps(RESPONSE)
            result = env.submit(resume_text=SOURCE, job_description=CORPAY)
            request = CoverLetterRequest(resume_text=SOURCE, job_description=CORPAY, tailor_job_id=result["job_id"])
            for owner, update in (("other", {}), ("owner", {"tailor_job_id": uuid4()}),
                                  ("owner", {"resume_text": SOURCE + "\n- Changed facts."}),
                                  ("owner", {"job_description": BREZQ})):
                with self.subTest(owner=owner), self.assertRaises(HTTPException) as err:
                    letters.generate_letter(request.model_copy(update=update), owner, database=env.db)
                self.assertEqual(err.exception.status_code, 409)
            self.assertEqual(env.provider.call_count, 1)

    def test_vault_revision_and_manual_edits(self):
        profile = import_text(SOURCE)
        profile["facts"] = [fact.model_dump() for fact in profile["facts"]]
        profile.update(revision=3, resume_id=str(uuid4()))
        with workflow() as env, patch.object(service, "get_profile", return_value=profile) as get_profile:
            env.provider.return_value.text = json.dumps(dict(RESPONSE, summary="Invented SOAP and ERP integrations."))
            result = env.submit(resume_text=None, resume_id=UUID(profile["resume_id"]), job_description=CORPAY)
            req = CoverLetterRequest(resume_text="", job_description=CORPAY, tailor_job_id=result["job_id"],
                                     resume_id=result["resume_id"], profile_version=3)
            edited = req.model_copy(update={"edited_resume_text": SOURCE.replace("Backend developer", "Java developer")})
            self.assertNotEqual(report_key("owner", "ai_coverletter", req),
                                report_key("owner", "ai_coverletter", edited))
            with patch.object(letters.ai_gateway, "generate") as provider, patch.object(letters, "export", return_value={}):
                provider.return_value.data = letters.LetterDraft(**LETTER)
                letters.generate_letter(edited, "owner", database=env.db)
                get_profile.assert_called_with(env.db, "owner", profile["resume_id"], 3)
                payload = provider.call_args.kwargs["payload"]
                self.assertIn("Java developer", str(payload["edited_reference"]))
                self.assertIn("tailored_reference", payload)
                self.assertNotIn("Invented SOAP", str(payload))
                self.assertIn("5,000+ TPS", str(payload["candidate"]))
                with self.assertRaises(HTTPException):
                    letters.generate_letter(req.model_copy(update={"resume_id": uuid4()}), "owner", database=env.db)
                get_profile.side_effect = ProfileConflict
                with self.assertRaises(HTTPException):
                    letters.generate_letter(req, "owner", database=env.db)
                provider.assert_called_once()

    def test_corpay_export_and_cache(self):
        with workflow() as env, patch.object(gateway, "get_redis_client", return_value=env.redis):
            env.provider.return_value.text = json.dumps(RESPONSE)
            inputs = dict(resume_text=SOURCE, job_description=CORPAY)
            result = env.submit(**inputs)
            prompt = json.loads(env.provider.call_args.kwargs["contents"])
            self.assertEqual(prompt["projects"][2]["tools"], "Python, FastAPI")
            self.assertTrue(env.submit(**inputs)["cached"])
            word = env.submit(**inputs, job_id=UUID(result["job_id"]), export_format="docx")
            self.assertEqual(env.provider.call_count, 1)
            env.provider.return_value.text = json.dumps(LETTER)
            request = CoverLetterRequest(**inputs, tailor_job_id=result["job_id"])
            letter = letters.generate_letter(request, "owner", database=env.db)
            self.assertEqual(env.provider.call_count, 2)
            payload = json.loads(env.provider.call_args.kwargs["contents"])
            self.assertNotRegex(str(payload["candidate"]), "SOAP|ERP|onboarding")
            self.assertNotRegex(str(payload), "Alex Example|alex@example.org|github.com/example")
            self.assertEqual(payload["target"]["company"], "Corpay")
            self.assertIn("SOAP", str(payload["job"]))
            self.assertIn("project_order", payload["tailored_reference"])
            self.assertTrue(letter["complete"])
            for text in (str(prompt["projects"]), str(payload["candidate"]), env.read_pdf(result),
                         env.read_word(word), env.read_pdf(letter), env.read_word(letter)):
                for term in METRICS:
                    self.assertIn(term, text)
                self.assertNotRegex(text, "SOAP|ERP")
