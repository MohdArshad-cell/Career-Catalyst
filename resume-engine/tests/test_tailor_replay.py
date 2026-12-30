"""Hand-written responses. No inference, quota reset or live credentials."""
import base64
import json
from pathlib import Path
from unittest import TestCase

import pymupdf

from app.services.ai_gateway import registry
from app.services.tailor import generation as g, telemetry, validation as v
from app.services.tailor.ingest import import_text
from compare_tailor import comparison_settings
from explain_tailor import diagnose
from test_tailor_stability import workflow


CASES = json.loads(Path(__file__).with_name("tailor_replay.json").read_text(encoding="utf8"))


class IndependentRewrites(TestCase):
    def test_exports(self):
        for name, case in CASES.items():
            with self.subTest(name=name), workflow() as env:
                report = diagnose(case)
                accepted = {0, 1, 4} if name == "java" else {0, 1}
                self.assertEqual({e["id"] for e in report["edits"] if e["accepted"]}, accepted)
                self.assertEqual(report["counts"]["recovered_edits"], int(name in ("data", "project")))
                self.assertEqual(report["summary"]["source"], "gemini")
                env.provider.return_value.text = json.dumps(case["response"])
                with telemetry.baseline("tailor") as stats:
                    out = env.submit(resume_text=case["resume"], job_description=case["job"])
                self.assertEqual(env.provider.call_count, 1)
                self.assertEqual(stats.values["accepted_edits"], len(accepted))
                self.assertEqual(out["charged_credits"], 3)
                text = env.read_pdf(out)
                self.assertIn(report["summary"]["final"], text)
                for edit in report["edits"]:
                    self.assertIn(edit["final"], text)
                    if edit["accepted"]:
                        self.assertNotEqual(edit["original"], edit["final"])
                    else:
                        self.assertEqual(edit["original"], edit["final"])
                for invention in ("Databricks", "40 clients", "Certified Scrum Master", "Licensed nurse",
                                  "five contractors", "Led testing", "24%", "9 production lines"):
                    self.assertNotIn(invention, text)
                self.assertLess(text.index("Alex Example"), text.index("Summary"))
                self.assertLess(text.index("Summary"), text.index("Experience"))
                self.assertIn("Example Institute of Technology Bristol, UK", text)
                self.assertIn("alex@example.org", text)
                if name == "java":
                    self.assertLess(text.index("Billing Replay"), text.index("Catalog Index"))
                    self.assertIn("Languages: Java, SQL", text)
                    self.assertIn("Reduced billing errors by 18%", text)
                    self.assertIn("Cut reconciliation time by 26%", text)
                with pymupdf.open(stream=base64.b64decode(out["pdf_base64"]), filetype="pdf") as doc:
                    self.assertEqual(len(doc), 1)
                    self.assertIn("mailto:alex@example.org", [l.get("uri") for l in doc[0].get_links()])
                    self.assertLess(doc[0].search_for("Institute of Technology")[0].x1,
                                    doc[0].search_for("Bristol")[0].x0)

    def test_restored_and_reordered(self):
        first = diagnose(CASES["data"])["edits"][0]
        self.assertEqual(first["failed_function"], "claim_reason")
        self.assertEqual(first["recovery"], "verified")
        self.assertEqual(first["final"], "Built inventory pipelines using Python. Monitored daily loads in Airflow.")
        self.assertIn("Databricks", first["differences"]["new_tools"])
        self.assertEqual(diagnose(CASES["project"])["edits"][1]["final"],
                         "Tracked contractor schedules in Primavera. Prepared weekly reports in Excel.")
        result = diagnose(CASES["mechanical"])["edits"][2]
        self.assertEqual(result["failed_function"], "metric_reason")
        self.assertTrue(result["differences"]["lost_metrics"])

    def test_relationship_boundaries(self):
        self.assertIsNone(v.edit_reason(
            "Analyzed customer data using SQL and Tableau, reducing errors by 23%.",
            "Used Tableau and SQL to analyze customer data. Reduced errors by 23%."))
        for source, candidate in [
            ("Designed fixtures. Reduced downtime by 22%.",
             "Reduced downtime by 22% by designing fixtures."),
            ("Reviewed claims, reducing errors by 7%.",
             "Reduced errors by 7% by approving claims."),
            ("Monitored machines, reducing downtime by 2 days.",
             "Reduced downtime to 2 days by monitoring machines."),
            ("Reviewed invoices and approved refunds.", "Approved invoices and reviewed refunds."),
            ("Invoices were reviewed by contractors.", "Reviewed invoices."),
            ("Coordinated inspections with contractors.", "Led inspections with contractors."),
            ("Built scripts in Python 3.", "Built scripts in Python 2."),
            ("Reviewed payments at Grove.", "Reviewed payments at North."),
        ]:
            with self.subTest(candidate=candidate):
                self.assertIsNotNone(v.edit_reason(source, candidate))
                self.assertFalse(v.safe_summary(source, candidate))

    def test_independent_summary_and_local_fallback(self):
        case = CASES["java"]
        evidence = g.resume_evidence(g.prepare(import_text(case["resume"]), case["job"])[2])
        self.assertTrue(v.safe_summary(evidence, "Java Developer with expertise in Kafka and PostgreSQL."))
        self.assertFalse(v.safe_summary(evidence, "Java Developer with expertise in Kafka and Rust."))
        self.assertFalse(v.safe_summary(evidence, "Reduced billing errors by 26%."))
        self.assertFalse(v.safe_summary(evidence, "Senior Java Developer with skills in Java."))
        proposal = dict(summary="Licensed accountant.", edits=[])
        fixture = dict(case, response=proposal, resume=case["resume"].replace(
            "Java Developer.", "Seeking a challenging opportunity. Won a scholarship in 2020."))
        result = diagnose(fixture)
        self.assertEqual(result["mode"], "local")
        self.assertEqual(result["summary"]["source"], "local")
        self.assertIn("Won a scholarship in 2020.", result["summary"]["final"])
        self.assertNotIn("Seeking", result["summary"]["final"])
        self.assertEqual(result["counts"]["summary_accepted"], 0)

    def test_comparison_preserves_quota_and_project_access(self):
        names = [registry.PRIMARY, "gemini-helium"]
        env = dict(GOOGLE_API_KEYS="fake-key", AI_PROJECT_IDS="test", AI_FALLBACK_MODELS=names[1])
        with self.assertRaises(ValueError):
            list(comparison_settings(registry.configure(env), names))
        env["AI_MODEL_CONFIG"] = json.dumps({names[1]: {"projects": ["test"]}})
        cfg = registry.configure(env)
        configs = list(comparison_settings(cfg, names))
        self.assertEqual(len(configs), 2)
        for name, single in zip(names, configs):
            self.assertEqual([m.model_id for m in single.models], [name])
            self.assertEqual(single.models[0].thinking_level, "minimal")
            self.assertEqual(single.keys, cfg.keys)
            self.assertEqual(single.limits, cfg.limits)
            self.assertEqual(single.attempts, 1)
            self.assertFalse(single.fallback)
