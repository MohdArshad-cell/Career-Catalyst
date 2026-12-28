"""Offline regression checks. Run from resume-engine with unittest discover -s tests."""
from unittest import TestCase
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pymupdf

from app.services.tailor import generation as g, service, telemetry
from app.services.tailor.alignment import improvement, job_weights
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

    def test_no_charge_original(self):
        result, actions = self.run_job(WEAK.lower())
        self.assertEqual(result["charged_credits"], 0)
        self.assertIn("original wording", result["warnings"][0])
        self.assertEqual(actions, ["hold", "dispatch", "fail"])

    def test_verified_once(self):
        result, actions = self.run_job(JAVA)
        self.assertEqual(result["charged_credits"], 3)
        self.assertEqual(actions, ["hold", "dispatch", "verified_ready"])
