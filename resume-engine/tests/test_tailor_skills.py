"""Synthetic resumes and hand-written Gemini responses, rendered by the real exporters."""
import base64
import json
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

import pymupdf

from app.services.tailor.export_checks import normalize
from app.services.tailor.ingest import import_text
from test_tailor_stability import workflow


# Role, job priority, old label, revised label, skills, original point, replacement point.
PROFILES = [
    ("Junior Java Backend Developer", "Secure and test Spring Boot APIs",
     "AI & Machine Learning", "Testing & Security", "JUnit, Mockito, Spring Security, JWT",
     "Wrote JUnit tests using Mockito for Spring Boot order endpoints to check expired and missing JWTs.",
     "Tested how Spring Boot order endpoints handle missing and expired JWTs using JUnit and Mockito."),
    ("Full Stack Developer", "Build accessible order tracking interfaces",
     "Web", "Frontend Development", "React, TypeScript, HTML",
     "Used React and TypeScript for an order status page with keyboard navigation.",
     "Built a keyboard-accessible order tracking page in React and TypeScript so customers could check delivery status."),
    ("Data Scientist", "Validate weekly demand forecasts",
     "Tools", "AI & Machine Learning", "scikit-learn, time series forecasting",
     "Compared weekly forecasts from scikit-learn models with actual sales for each store.",
     "Evaluated weekly demand forecasts by comparing scikit-learn predictions with recorded sales at each store."),
    ("Mechanical Engineer", "Investigate premature pump failures",
     "Technical", "Reliability Engineering", "Endurance testing, vibration analysis",
     "Used vibration analysis to identify bearing wear during pump endurance testing.",
     "Diagnosed bearing wear in hydraulic pumps by analyzing vibration readings collected during endurance tests."),
    ("Business Analyst", "Clarify approval requirements for finance teams",
     "Other", "Business Analysis", "Process mapping, requirements gathering",
     "Worked with finance to document invoice approval steps and identify duplicate checks.",
     "Mapped invoice approvals with finance stakeholders to identify duplicate checks and document review requirements."),
    ("Senior Software Engineer", "Improve reliability of payment processing",
     "Backend", "Distributed Systems & Messaging", "Apache Kafka, event streaming",
     "Led a team migrating payment events to Kafka and reduced processing delays by 23%.",
     "Led the migration of payment events to Apache Kafka with the payments team, reducing processing delays by 23%."),
    ("Engineering Graduate", "Analyze laboratory measurements",
     "Coursework", "Data Analysis", "Python, Excel",
     "Used Python to compare laboratory measurements against Excel calculations for a class project.",
     "Compared laboratory readings with spreadsheet calculations using Python to identify discrepancies in a course project."),
]


def sample(profile):
    role, priority, old, category, skills, original, replacement = profile
    graduate = role == "Engineering Graduate"
    heading = "Projects\nLaboratory study | Python" if graduate else (
        f"Experience\n{role} | Example Labs | Jan 2024 - Dec 2025")
    source = "\n".join([
        "Alex Example", "alex@example.org | https://github.com/example",
        "Skills", old + ": " + skills, "Languages: French, English",
        heading, "- " + original, "- Documented findings for the team.",
    ])
    response = dict(summary="", edits=[dict(id=0, text=replacement)], skills=[
        dict(id=1, text="English, French"), dict(id=0, category=category, text=skills)])
    return dict(resume_text=source, job_description=role + "\nRequired: " + priority), response


class SkillExports(TestCase):
    def test_raw_category_only_export_and_replay(self):
        inputs, _ = sample(PROFILES[0])
        profile = import_text(inputs["resume_text"])
        profile["warnings"] = ["Uncertain layout"]
        with workflow() as env, patch("app.services.tailor.service.import_text", return_value=profile):
            # The raw ID is a line position, including the Skills heading.
            change = dict(id=1, category="Testing & Security", text=PROFILES[0][4])
            env.provider.return_value.text = json.dumps(dict(summary="", edits=[], skills=[change]))
            result = env.submit(**inputs)
            cached = env.submit(**inputs)
            self.assertIn("Testing & Security: " + change["text"], env.read_pdf(result))
            self.assertNotIn("AI & Machine Learning", env.read_pdf(result))
            self.assertEqual(result["pdf_base64"], cached["pdf_base64"])
            self.assertEqual((result["charged_credits"], cached["charged_credits"]), (3, 0))
            self.assertEqual(env.provider.call_count, 1)

    def test_industry_labels_reach_downloads(self):
        for profile in PROFILES:
            with self.subTest(role=profile[0]), workflow() as env:
                inputs, response = sample(profile)
                env.provider.return_value.text = json.dumps(response)
                result = env.submit(**inputs)
                docx = env.submit(**inputs, job_id=UUID(result["job_id"]), export_format="docx")
                self.assertEqual((result["charged_credits"], docx["charged_credits"]), (3, 0))
                self.assertEqual(env.provider.call_count, 1)
                self.assertEqual(result["skill_edits"], 2)
                resume = env.row["approved_edits"][0]["resume"]
                entry = (resume.get("experience") or resume["projects"])[0]
                self.assertEqual(entry["descriptionPoints"], [profile[-1], "Documented findings for the team."])
                with pymupdf.open(stream=base64.b64decode(result["pdf_base64"]), filetype="pdf") as pdf:
                    self.assertEqual(len(pdf), 1)
                for output in (env.read_pdf(result), env.read_word(docx)):
                    for phrase in (profile[3] + ": " + profile[4], "Languages: English, French", profile[-1]):
                        self.assertIn(normalize(phrase), normalize(output))
