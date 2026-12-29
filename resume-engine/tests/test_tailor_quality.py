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
from app.services.tailor import generation as g, service, telemetry
from app.services.tailor.alignment import improvement, job_weights, relevance
from app.services.tailor.contracts import TailorRequest
from app.services.tailor.ingest import import_file, import_text
from app.services.tailor.validation import edit_reason, safe_edit, safe_summary


JAVA = "Built REST APIs using Java 17 and Spring Boot."
WEAK = "Responsible for developing REST APIs using Java 17 and Spring Boot."
JD = "Must have Java 17 and Spring Boot. Experience with REST APIs.\nPreferred: Kubernetes."


def proposal(text, summary=""):
    return g.Proposal(summary=summary, edits=[g.Edit(id=0, text=text)])


class Evidence(TestCase):
    def test_injected_capabilities(self):
        for addition in ("for a microservices platform", "with multithreading", "using event sourcing",
                         "using Zero Trust", "with Kubernetes", "and trained new developers"):
            with self.subTest(addition=addition):
                self.assertFalse(safe_edit(JAVA, JAVA[:-1] + " " + addition + "."))

    def test_attribution(self):
        self.assertFalse(safe_edit("Participated in release planning.", "Led release planning."))
        self.assertFalse(safe_edit("Assisted with developing REST APIs.", "Developed REST APIs."))
        self.assertFalse(safe_edit("Built Java APIs.", "Built Java 17 APIs."))
        self.assertFalse(safe_summary("Built Java APIs.\nDeployed Kubernetes clusters.",
                                      "Deployed Java APIs on Kubernetes."))

    def test_job_and_other_employer_are_not_evidence(self):
        profile = import_text("Experience\nEngineer | First | 2021 - 2022\n- " + WEAK +
                              "\nEngineer | Next | 2022 - Present\n- Built microservices.")
        args = g.prepare(profile, JD + " Required microservices.")
        with telemetry.baseline("test") as m, self.assertRaises(g.NoImprovement):
            g.apply_proposal(*args, proposal(JAVA[:-1] + " for a microservices platform."))
        self.assertEqual(m.values["unsupported_edits"], 1)
        self.assertNotIn("microservices", str(m.values))

    def test_aliases_and_paraphrases(self):
        for before, after in (
            (JAVA, "Implemented RESTful APIs using Java 17 and Spring Boot."),
            ("Developed APIs using Postgres.", "Implemented APIs using PostgreSQL."),
            ("Reduced latency by 25%.", "Decreased response time by 25%."),
            ("Maintained Kubernetes clusters.", "Maintained K8s clusters."),
        ):
            with self.subTest(after=after):
                self.assertIsNone(edit_reason(before, after))

    def test_metric_binding(self):
        for wrong in ("Increased costs by 15%.", "Reduced costs by 15 hours.",
                      "Reduced costs by 50%.", "Reduced latency by 15%.", "Reduced costs."):
            self.assertFalse(safe_edit("Reduced costs by 15%.", wrong))
        self.assertFalse(safe_edit("Used Java 17 and Python 3.", "Used Java 3 and Python 17."))
        self.assertTrue(safe_edit("Reduced latency by 20 milliseconds.", "Decreased response time by 20 ms."))

    def test_diagnostic_categories(self):
        for change, reason in (
            (JAVA[:-1] + " using Docker.", "unsupported_technology"),
            (JAVA[:-1] + " with multithreading.", "unsupported_capability"),
            (JAVA[:-1] + " and mentored interns.", "responsibility"),
            (JAVA.replace("Built", "Led"), "ownership"),
            (JAVA.replace("17", "21"), "changed_numbers"),
            (JAVA.replace(" 17", ""), "missing_metrics"),
            (JAVA.replace("using", "without"), "semantic_mismatch"),
        ):
            with self.subTest(reason=reason):
                self.assertEqual(edit_reason(JAVA, change), reason)

    def test_professions(self):
        for source, edit, invented in (
            ("analyzing sales data using Python", "Analyzed sales data using Python", "predictive modeling"),
            ("testing hydraulic pumps", "Tested hydraulic pumps", "finite element analysis"),
            ("monitoring patient vitals", "Monitored patient vitals", "emergency triage"),
            ("preparing quarterly financial reports", "Prepared quarterly financial reports", "risk modeling"),
            ("coordinating email campaigns", "Coordinated email campaigns", "audience segmentation"),
            ("reviewing construction schedules", "Reviewed construction schedules", "contract negotiation"),
        ):
            with self.subTest(field=source):
                before = "Responsible for " + source + "."
                self.assertTrue(safe_edit(before, edit + "."))
                self.assertGreater(improvement(before, edit, job_weights(source)), 0)
                self.assertFalse(safe_edit(before, edit + " and " + invented + "."))

    def test_seniority_and_versioned_skills(self):
        profile = import_text("Technical Skills\nLanguages: Java 17, C#, C++, Java 17, Java 21\n"
                              "Projects\nInternship | Java\n- " + WEAK)
        resume, _, data = g.prepare(profile, JD)
        self.assertEqual(resume["skills"], [{"name": "Languages", "value": "Java 17, C#, C++, Java 21"}])
        self.assertIn("kubernetes", data["alignment"]["unsupported"])
        self.assertFalse(safe_summary(g.resume_evidence(data), "Senior engineer with 10 years using Java."))

    def test_partial_response_and_invalid_summary(self):
        args = g.prepare(import_text("Projects\nPortal | Java\n- " + WEAK + "\n- Built an app."), JD)
        parsed = g.parse_proposal('{"summary":"Expert in Kubernetes.","edits":[null,'
                                  '{"id":0,"text":"**' + JAVA + '**"},{"id":1,"text":"unfinished', True)
        result = g.apply_proposal(*args, parsed)["resume"]
        self.assertEqual(result["projects"][0]["descriptionPoints"], [JAVA, "Built an app."])
        self.assertFalse(result.get("summary"))

    def test_summary_recovery(self):
        supported = "Java developer with experience in Spring Boot and REST APIs."
        evidence = "Java developer\nSpring Boot\nREST APIs"
        summary, gain = g.select_summary("", supported + " Led an investment team.", evidence, [], job_weights(JD))
        self.assertEqual(summary, supported)
        self.assertGreater(gain, 0)
        original = "Reduced costs by 25%."
        self.assertEqual(g.select_summary(original, supported, evidence, [], job_weights(JD)), (original, 0))

    def test_local_fallback_and_order(self):
        profile = import_text("Skills\nLanguages: Java, Python\nFrameworks: Spring Boot\n"
                              "Experience\nSoftware Engineer | Acme | 2022 - Present\n"
                              "- Wrote reports.\n- " + WEAK)
        args = g.prepare(profile, JD)
        self.assertEqual(args[2]["alignment"]["priority_ids"][0], 1)
        resume = g.apply_proposal(*args, g.Proposal(summary="Managed a team of 18.",
                                  edits=[g.Edit(id=1, text=JAVA)]))["resume"]
        self.assertEqual(resume["experience"][0]["descriptionPoints"], [JAVA, "Wrote reports."])
        self.assertEqual(resume["summary"], "Software Engineer with skills in Spring Boot and Java.")

    def test_valid_summary_survives_rejected_edit(self):
        profile = import_text("Skills\nLanguages: Java, Python\nFrameworks: Spring Boot\n"
                              "Experience\nSoftware Engineer | Acme | 2022 - Present\n- " + JAVA)
        summary = "Software engineer with skills in Java and Spring Boot."
        resume = g.apply_proposal(*g.prepare(profile, JD), proposal("Invented a new tool.", summary))["resume"]
        self.assertEqual(resume["summary"], summary)
        self.assertEqual(resume["experience"][0]["descriptionPoints"], [JAVA])

    def test_cosmetics_and_low_value(self):
        for edit in (JAVA.lower(), JAVA[:-1], JAVA.replace("Built", "Implemented")):
            args = g.prepare(import_text("Projects\nPortal | Java\n- " + JAVA), JD)
            with self.assertRaises(g.NoImprovement):
                g.apply_proposal(*args, proposal(edit))
        args = g.prepare(import_text("Experience\nSenior Engineer | Acme | 2016 - Present\n- " +
                                     WEAK + "\n- Reviewed system performance." * 9), JD)
        with self.assertRaises(g.NoImprovement):
            g.apply_proposal(*args, proposal(JAVA))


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


class Workflow(TestCase):
    def run_job(self, edit):
        request = TailorRequest(resume_text="Projects\nCareer Catalyst | Java\n- " + WEAK,
                                job_description=JD, processing_consent=True, template_name="classic")
        job = dict(job_id=str(uuid4()), lease_token="lease", status="claimed")
        marker, state, actions = {}, {}, []
        redis = MagicMock()
        redis.get.side_effect = marker.get
        redis.set.side_effect = lambda k, v, ex: marker.update({k: v})

        def transition(db, owner, job, action, *args):
            actions.append(action)
            if action == "verified_ready":
                job["status"] = "ready"
            return {"hold": "held", "dispatch": "dispatched", "fail": "failed", "verified_ready": "ready"}[action]

        def rpc(db, name, **kw):
            if name == "checkpoint_tailor_edits":
                state["edits"] = kw["p_edits"]
                return True
            if name == "find_tailor_job":
                return job
            if name == "tailor_render_checkpoint":
                return dict(edits=state["edits"], state="ready", lease_token="lease")
            raise AssertionError(name)

        def generate(data, redis, owner, dispatch):
            self.assertTrue(dispatch())
            return proposal(edit)

        with patch.multiple(service, TAILOR_REMOTE_ALLOWED=True, TAILOR_ATOMIC_CREDITS_ENABLED=True,
                            claim=MagicMock(return_value=job), rpc=rpc, transition=transition,
                            get_redis_client=lambda: redis), patch.object(service, "generate", side_effect=generate) as ai, \
                patch.object(service, "render", side_effect=lambda *_: {"warnings": [], "pdf_base64": "pdf"}) as render:
            run = lambda req: service.run_tailoring_request(req, None, "owner")
            result = run(request)
            self.assertEqual(run(request)["charged_credits"], 0)
            replay = request.model_copy(update={"job_id": UUID(job["job_id"]), "template_name": "modern_line"})
            self.assertEqual(run(replay)["charged_credits"], 0)
            self.assertEqual(run(replay)["charged_credits"], 0)
            self.assertEqual(run(replay.model_copy(update={"export_format": "docx"}))["charged_credits"], 0)
            self.assertEqual(ai.call_count, 1)
            self.assertEqual(render.call_count, 3)
        return result, actions

    def test_no_charge_local(self):
        result, actions = self.run_job(WEAK.lower())
        self.assertEqual(result["charged_credits"], 0)
        self.assertEqual(result["mode"], "local_match")
        self.assertIn("Locally optimized", result["warnings"][0])
        self.assertEqual(actions, ["hold", "dispatch", "fail"])

    def test_verified_once(self):
        result, actions = self.run_job(JAVA)
        self.assertEqual(result["charged_credits"], 3)
        self.assertEqual(actions, ["hold", "dispatch", "verified_ready"])


TASKS = "Responsible for building REST APIs in Java and testing services in Python."
GOOD = "Built REST APIs using Java and performed service testing with Python."
SWAPPED = "Built REST APIs in Python and tested services in Java."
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
        {"id": 7, "text": "Led an engineering team."},
    ],
    "projects": [0, 1], "headings": [], "focus_terms": ["Java 17", "Spring Boot", "SOAP"],
}


class Relationships(TestCase):
    def test_task_and_flow(self):
        for source, valid, wrong in (
            (TASKS, GOOD, SWAPPED),
            (FLOW, "Integrated data from MySQL into PostgreSQL.", REVERSED),
            ("Developed dashboards in Python and tested models in R.",
             "Tested models in R and developed dashboards in Python.",
             "Tested dashboards in Python and developed models in R."),
            ("Reduced costs by 20% and increased sales by 10%.",
             "Increased sales by 10% and reduced costs by 20%.",
             "Reduced costs by 10% and increased sales by 20%."),
            ("Reviewed 12 permits and inspected 8 buildings.",
             "Inspected 8 buildings and reviewed 12 permits.",
             "Reviewed 8 permits and inspected 12 buildings."),
            ("Assisted with testing in Java and developed reports in Python.",
             "Developed reports in Python and assisted with testing in Java.",
             "Tested in Java and assisted with developing reports in Python."),
        ):
            with self.subTest(source=source):
                self.assertIsNone(edit_reason(source, valid))
                self.assertFalse(safe_edit(source, wrong))
                self.assertFalse(safe_summary(source, wrong))
        self.assertTrue(safe_edit(WEAK, ENGINEERED))
        self.assertFalse(safe_summary("Junior analyst\nSenior engineer", "Senior analyst."))
        self.assertFalse(safe_summary("Used Java 17 and Python 3.", "Used Java 3 and Python 17."))

    def test_alternatives_and_categories(self):
        weights = job_weights(ROLE)
        hints = g.prepare(import_text(RESUME), ROLE)[2]["alignment"]
        self.assertIn("java 17", hints["matched"])
        self.assertNotIn("java 11", hints["unsupported"])
        self.assertIn("mysql", hints["matched"])
        self.assertNotIn("relational", hints["unsupported"])
        self.assertGreater(relevance("Java 17", weights), relevance("Java 21", weights))
        self.assertGreater(relevance("MySQL", weights), relevance("Redis", weights))
        for job, example in (("Data visualization", "Tableau"), ("Machine learning", "PyTorch"),
                             ("Patient monitoring", "vitals"), ("Project scheduling", "Primavera"),
                             ("Circuit simulation", "LTspice"), ("Digital marketing", "SEO"),
                             ("Requirements analysis", "acceptance criteria")):
            self.assertGreater(relevance(example, job_weights(job)), 0)

    def test_results_stay_with_their_actions(self):
        source = "Built dashboards, reducing costs by 25% and automated tests, reducing latency by 10%."
        swapped = "Built dashboards, reducing latency by 10% and automated tests, reducing costs by 25%."
        reordered = "Automated tests, reducing latency by 10% and built dashboards, reducing costs by 25%."
        self.assertTrue(safe_edit(source, reordered))
        self.assertFalse(safe_edit(source, swapped))
        self.assertFalse(safe_summary(source, swapped))
        sentence = "Built dashboards for regional operations and reporting teams, reducing monthly reporting costs by 25% across all offices."
        self.assertTrue(safe_edit(sentence, sentence.replace(", reducing", ". Reduced")))
        self.assertFalse(safe_edit("Trained managers to coach staff.", "Trained staff to coach managers."))
        self.assertFalse(safe_summary("Java developer\nPython analyst", "Python developer."))
        self.assertTrue(safe_summary("Java developer\nPython analyst", "Java developer with Python skills."))

    def test_shared_actions_and_claims(self):
        for source, wrong in [
            ("Reviewed 12 invoices and 8 receipts.", "Reviewed 8 invoices and 12 receipts."),
            ("Built APIs in Java and jobs in Python.", "Built APIs in Python and jobs in Java."),
            ("Migrated MySQL to PostgreSQL.", "Migrated PostgreSQL to MySQL."),
            ("Analyzed data for Acme and tested systems for Bright.",
             "Analyzed data for Bright and tested systems for Acme."),
        ]:
            self.assertFalse(safe_edit(source, wrong))
            self.assertFalse(safe_summary(source, wrong))

    def test_anchor_and_unique_achievement(self):
        args = g.prepare(import_text("Projects\nInventory | Java\n- " + WEAK), ROLE)
        edit = g.Edit(id=0, anchor="Responsible for developing", text="Engineered")
        result = g.apply_proposal(*args, g.Proposal(summary="", edits=[edit]))
        self.assertEqual(result["resume"]["projects"][0]["descriptionPoints"],
                         ["Engineered REST APIs using Java 17 and Spring Boot."])
        summary, _ = g.select_summary("Reduced costs by 30%.", "Java developer with experience in Spring Boot and Git.",
                                      "Java developer\nSpring Boot\nGit\nReduced costs by 30%.", [], job_weights(ROLE))
        self.assertIn("Reduced costs by 30%", summary)

    def test_professional_rewrites_reach_output(self):
        for role, duty, rewrite, job in (
            ("Data Analyst", "analyzing sales data with Python", "Analyzed sales data using Python", "Python sales analysis"),
            ("Mechanical Engineer", "testing hydraulic pumps", "Performed hydraulic pump testing", "Hydraulic pump testing"),
            ("Registered Nurse", "monitoring patient vitals", "Monitored patient vitals", "Patient monitoring"),
            ("Financial Analyst", "reconciling monthly accounts", "Reconciled monthly accounts", "Monthly account reconciliation"),
            ("Marketing Coordinator", "coordinating email campaigns", "Coordinated email campaigns", "Digital marketing"),
            ("Construction Manager", "reviewing construction schedules", "Reviewed construction schedules", "Project scheduling"),
            ("Business Analyst", "gathering business requirements", "Collected business requirements", "Requirements analysis"),
            ("Team Lead", "planning team schedules", "Planned team schedules", "People management"),
        ):
            with self.subTest(job=job):
                row = f"Experience\n{role} | Example | 2022 - Present\n- Responsible for {duty}."
                data = g.prepare(import_text(row), job)
                model = g.parse_proposal(json.dumps({"summary": "", "edits": [{"id": 0, "text": rewrite + "."}]}))
                final = g.apply_proposal(*data, model)["resume"]
                self.assertEqual(final["experience"][0]["descriptionPoints"], [rewrite + "."])

    def test_independent_sentence_recovery(self):
        source = WEAK + " Reduced latency by 20%."
        result = g.apply_proposal(*g.prepare(import_text("Projects\nPortal\n- " + source), ROLE),
                                  proposal(ENGINEERED + " Reduced latency by 80%."))
        self.assertEqual(result["resume"]["projects"][0]["descriptionPoints"],
                         [ENGINEERED + " Reduced latency by 20%."])

    def test_summary_protects_unique_outcome(self):
        original = "Software engineer. Won a safety award."
        result = g.select_summary(original, "Software engineer with experience in Java and Python.",
                                  original + "\nJava\nPython", [], job_weights(ROLE))
        self.assertEqual(result, (original, 0))

    def test_local_modes(self):
        original = g.local_match(import_text("Projects\nPortal\n- " + JAVA), ROLE)
        self.assertEqual(original["mode"], "original")
        local = g.local_match(import_text("Projects\nPortal\n- " + WEAK), ROLE)
        self.assertEqual(local["mode"], "local_match")
        self.assertEqual(local["resume"]["projects"][0]["descriptionPoints"],
                         ["Developed REST APIs using Java 17 and Spring Boot."])


class ExportPipeline(TestCase):
    """Real parser, single-call SDK boundary, validator, renderer and export readers.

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
        self.assertEqual((result["mode"], result["charged_credits"]), ("ai_verified", 3))
        resume = self.row["approved_edits"][0]["resume"]
        self.assertEqual(resume["summary"], SUMMARY)
        self.assertEqual([s["value"] for s in resume["skills"]],
                         ["Java 17, Ruby, Python", "MySQL, Redis", "Spring Boot, Git"])
        self.assertEqual(resume["experience"][0]["descriptionPoints"],
                         [GOOD, FLOW, "Wrote documentation.", "Reduced latency by 25%."])
        self.assertEqual([p["name"] for p in resume["projects"]], ["Inventory", "Site"])
        self.assertEqual(resume["projects"][1]["descriptionPoints"], ["Created a website."])
        self.assertEqual(resume["education"][0]["institution"], "Example University")
        self.assertEqual(self.submit()["charged_credits"], 0)
        service._downloads.clear()
        self.assertEqual(self.submit()["pdf_base64"], result["pdf_base64"])
        word = self.submit(job_id=UUID(result["job_id"]), export_format="docx")
        for output in (self.read_pdf(result), self.read_word(word)):
            for expected in (SUMMARY, ENGINEERED, GOOD, FLOW, "Example University"):
                self.assertIn(expected, output)
            for invented in (REVERSED, "75%", "SOAP", "website with Spring Boot"):
                self.assertNotIn(invented, output)
        self.assertEqual(self.provider.call_count, 1)
        self.assertEqual(self.actions, ["hold", "dispatch", "verified_ready"])

    def test_partial_restart_other_worker_and_expiry(self):
        # One legitimate edit in a long resume is valuable but below the full price.
        self.request = self.request.model_copy(update={"resume_text": RESUME.replace(
            "Projects\n", "- Reviewed reports.\n- Documented releases.\nProjects\n")})
        self.provider.return_value.text = json.dumps(dict(MIXED, summary="", edits=MIXED["edits"][:5]))
        first = self.submit()
        job = UUID(first["job_id"])
        self.assertEqual(first["mode"], "verified_partial")
        self.assertIn(GOOD, self.read_pdf(first))
        self.assertNotIn(REVERSED, json.dumps(self.row))
        self.query.eq.assert_any_call("owner_id", "owner")
        self.query.eq.assert_any_call("id", str(job))
        self.query.eq.assert_any_call("state", "dispatched")
        self.query.eq.assert_any_call("lease_token", "lease")
        self.query.is_.assert_called_once_with("approved_edits", "null")
        self.assertEqual(self.row["state"], "expired")
        for args in ({"export_format": "docx", "job_id": job}, {"template_name": "modern_line", "job_id": job}, {}):
            service._downloads.clear()
            replay = self.submit(**args)
            self.assertEqual(replay["mode"], "verified_partial")
            self.assertEqual(replay["charged_credits"], 0)
            self.assertIn(GOOD, self.read_word(replay) if "export_format" in args else self.read_pdf(replay))
        with self.assertRaises(HTTPException) as denied:
            service.run_tailoring_request(self.request.model_copy(update={"job_id": job}), self.db, "other")
        self.assertEqual(denied.exception.status_code, 409)
        self.row["approved_edits"] = None
        with self.assertRaises(HTTPException) as expired:
            self.submit(job_id=job)
        self.assertEqual(expired.exception.status_code, 409)
        self.assertEqual(self.provider.call_count, 1)
        self.assertEqual(self.actions, ["hold", "dispatch"])

    def test_unusable_provider_response(self):
        self.provider.return_value.text = "not a proposal"
        result = self.submit()
        self.assertEqual((result["mode"], result["charged_credits"]), ("local_match", 0))
        self.assertIn("Developed REST APIs using Java 17 and Spring Boot.", self.read_pdf(result))
        self.assertEqual(self.actions, ["hold", "dispatch", "fail"])
        self.assertEqual(self.provider.call_count, 1)

    def test_provider_timeout_no_retry(self):
        self.provider.side_effect = TimeoutError()
        result = self.submit()
        self.assertEqual(result["mode"], "local_match")
        self.assertEqual(result["charged_credits"], 0)
        self.assertIn("Gemini was unavailable", result["warnings"][0])
        self.assertIn("Developed REST APIs using Java 17 and Spring Boot.", self.read_pdf(result))
        self.assertEqual(self.provider.call_count, 1)
