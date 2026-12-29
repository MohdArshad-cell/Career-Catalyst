"""Small, offline writing fixtures. Run with the existing unittest discovery command."""
from time import perf_counter
from uuid import UUID
import json
from unittest import TestCase

from app.services.tailor import telemetry
from app.services.tailor.export_checks import normalize
from test_tailor_stability import workflow

# Role, JD, demonstrated skills, original task, proposed task, outcome, strong evidence, unsupported claim.
CASES = [
    ("Java Developer", "Java 11 or Java 17\nSpring Boot\nREST APIs\nMicroservices\nSOAP Web Services\nWSDL\n"
     "XML\nSQL\nRelational databases\nMultithreading\nDebugging\nTroubleshooting\nGit",
     "Java 17, Spring Boot, MySQL, Git, Spring Security",
     "developing REST APIs using Java 17 and Spring Boot", "Engineered REST APIs with Java 17 and Spring Boot",
     "API latency by 35% using Redis", "Integrated data from MySQL into PostgreSQL", "SOAP microservices"),
    ("Full Stack Developer", "Build React dashboards and Node.js services for customer support teams. Use Git.",
     "React, Node.js, Git", "building customer dashboards using React",
     "Built customer dashboards with React", "page load time by 22%",
     "Connected support dashboards to Node.js services", "Kubernetes"),
    ("Data Scientist", "Analyze demand patterns with Python and SQL. Validate forecasts against weekly sales.",
     "Python, SQL, forecasting", "analyzing weekly sales data using Python",
     "Analyzed weekly sales data with Python", "forecast errors by 14%",
     "Validated demand forecasts against weekly sales", "deep learning"),
    ("Data Engineer", "Build SQL pipelines and integrate PostgreSQL data. Maintain nightly processing jobs.",
     "SQL, PostgreSQL, Python", "developing data pipelines using SQL",
     "Built data pipelines with SQL", "nightly processing time by 32%",
     "Integrated records from MySQL into PostgreSQL", "Spark"),
    ("Mechanical Engineer", "Test hydraulic pumps and document failures. Use CAD to review assemblies.",
     "CAD, hydraulic pumps, failure analysis", "testing hydraulic pumps", "Performed hydraulic pump testing",
     "assembly defects by 16%", "Documented pump failures during endurance tests", "finite element analysis"),
    ("Electrical Engineer", "Inspect distribution panels. Document commissioning results and electrical safety checks.",
     "electrical safety, commissioning, distribution panels", "inspecting distribution panels",
     "Inspected distribution panels", "commissioning delays by 12%",
     "Documented electrical safety checks for field crews", "high voltage certification"),
    ("Construction Coordinator", "Coordinate subcontractor schedules, track project milestones and review site reports.",
     "project scheduling, site reports, subcontractor coordination", "coordinating subcontractor schedules",
     "Coordinated subcontractor schedules", "site reporting delays by 20%",
     "Tracked project milestones across three sites", "contract negotiation"),
    ("Registered Nurse", "Monitor patient vitals and document changes for the nursing team during clinical handoffs.",
     "patient monitoring, clinical handoffs, patient education", "monitoring patient vitals",
     "Monitored patient vitals", "handoff delays by 12%",
     "Documented changes in patient condition for the nursing team", "emergency triage"),
    ("Business Analyst", "Gather business requirements and reconcile monthly financial reports with Excel.",
     "requirements analysis, Excel, financial reporting", "gathering business requirements",
     "Collected business requirements", "monthly reporting time by 25%",
     "Reconciled financial reports with Excel", "audit leadership"),
    ("Engineering Graduate", "Graduate placement using Python, Excel and data analysis for laboratory reports.",
     "Python, Excel, data analysis", "analyzing laboratory measurements using Python",
     "Analyzed laboratory measurements with Python", "data entry errors by 10%",
     "Prepared laboratory reports with Excel", "production deployment"),
]


# Two separate activities. The invalid rewrite exchanges the tools or recipients.
CONTEXT = [
    ("Reviewed endpoint changes with the development team", "Built order APIs in Java", "tested payloads in Python",
     "Assisted the security team with access reviews"),
    ("Reviewed dashboard designs with support agents", "Created layouts in React", "validated requests in Node.js",
     "Assisted the design team with usability reviews"),
    ("Reviewed seasonal trends with inventory planners", "Trained models in Python", "validated extracts in SQL",
     "Assisted the pricing team with demand analysis"),
    ("Reviewed ingestion failures with warehouse operators", "Validated extracts using SQL", "automated imports using Python",
     "Assisted the operations team with incident reviews"),
    ("Reviewed pump tolerances with machinists", "Designed assemblies using CAD", "checked clearances using gauges",
     "Assisted the quality team with supplier inspections"),
    ("Reviewed wiring diagrams with field technicians", "Measured resistance using a multimeter", "inspected panels using a thermal camera",
     "Assisted the commissioning team with safety checks"),
    ("Reviewed site access with subcontractors", "Prepared schedules for site managers", "documented changes for clients",
     "Assisted the site team with permit tracking"),
    ("Reviewed discharge instructions with patients", "Recorded observations for nurses", "prepared handouts for families",
     "Assisted the care team with patient education"),
    ("Reviewed reporting gaps with finance managers", "Analyzed invoices using Excel", "validated totals using SQL",
     "Assisted the finance team with month-end reviews"),
    ("Reviewed measurement errors with classmates", "Processed measurements using Python", "charted results using Excel",
     "Assisted the course team with laboratory setup"),
]


def fixture(case):
    role, job, skills, duty, rewrite, outcome, strong, unsupported = case
    a, b = skills.split(", ")[:2]
    graduate = role.endswith("Graduate")
    heading = "Projects\nCourse laboratory | Python" if graduate else (
        "Experience\n" + role + " | Northfield Group | Jan 2022 - Present")
    review, first, second, teamwork = CONTEXT[CASES.index(case)]
    for prep in (" using ", " in ", " for "):
        if prep in first and prep in second:
            left, a_tool = first.rsplit(prep, 1)
            right, b_tool = second.rsplit(prep, 1)
            swapped = f"{left}{prep}{b_tool} and {right}{prep}{a_tool}."
            break
    lead = ("Responsible for", "Worked on", "Tasked with", "Responsible for", "Duties included")[CASES.index(case) % 5]
    original = [
        f"{lead} {duty}.",
        f"Worked on reducing {outcome}." if lead != "Worked on" else f"Responsible for reducing {outcome}.",
        strong + ".",
        review + ".",
        first + " and " + second + ".",
        teamwork + ".",
    ]
    source = "\n".join([
        "Morgan Ellis", "morgan@example.org | https://github.com/example | https://www.linkedin.com/in/example",
        "Summary", role + ".", "Skills", "Core: " + skills,
        heading, *["- " + row for row in original],
        "Education", "Bachelor of Science | Example University | 2021",
    ])
    summary = f"{role} with experience in {a} and {b}. {strong}. Reduced {outcome}."
    proposed = [
        rewrite + ".", "Cut " + outcome.split(" by ")[0] + ".", strong + ".",
        review + " using " + unsupported + ".",
        swapped,
        teamwork.replace("Assisted", "Led") + ".",
    ]
    response = {"summary": summary + " Led a team of 40 specialists.",
                "edits": [dict(id=i, text=text) for i, text in enumerate(proposed)],
                "focus_terms": [a, b, unsupported]}
    return source, original, response


def generate_case(case):
    source, original, response = fixture(case)
    with workflow() as env:
        env.provider.return_value.text = json.dumps(response)
        env.request = env.request.model_copy(update={"resume_text": source, "job_description": case[1]})
        with telemetry.baseline("tailor") as measurements:
            start = perf_counter()
            result = env.submit()
            elapsed = perf_counter() - start
        start = perf_counter()
        cached = env.submit()
        cache_time = perf_counter() - start
        word = env.submit(job_id=UUID(result["job_id"]), export_format="docx")
        resume = env.row["approved_edits"][0]["resume"]
        env.assertEqual(env.provider.call_count, 1)
        env.assertEqual((result["charged_credits"], cached["charged_credits"], word["charged_credits"]), (3, 0, 0))
        env.assertEqual(env.actions, ["hold", "dispatch", "verified_ready"])
        env.assertEqual(measurements.values["accepted_edits"], 2)
        env.assertEqual(measurements.values["summary_recovered"], 1)
        env.assertEqual(resume["summary"], response["summary"].split(" Led a team")[0])
        approved = (resume.get("experience") or resume["projects"])[0]["descriptionPoints"]
        expected = [case[4] + ".", "Cut " + case[5] + ".", *original[2:]]
        env.assertCountEqual(approved, expected)
        for output in [env.read_pdf(result), env.read_word(word)]:
            for row in [resume["summary"], *expected]:
                env.assertIn(normalize(row), normalize(output))
            for invented in ["40 specialists", case[-1], response["edits"][4]["text"], response["edits"][5]["text"]]:
                env.assertNotIn(invented, output)
        return dict(case=case, source=source, original=original, proposal=response, resume=resume,
                    approved=approved, pdf=result["pdf_base64"], docx=word["docx_base64"],
                    elapsed=elapsed, cache_time=cache_time, metrics=dict(measurements.values))


class DomainExports(TestCase):
    def test_ten_professions(self):
        for case in CASES:
            with self.subTest(role=case[0]):
                generate_case(case)
