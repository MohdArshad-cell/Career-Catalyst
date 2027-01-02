"""Offline checks for the instructions actually sent to the Tailor gateway."""
from unittest import TestCase
from unittest.mock import patch

from fastapi import HTTPException
from app.services.ai_gateway.gemini import schema_for
from app.services.tailor import generation as g
from app.services.tailor.ingest import import_text


class TailorPrompt(TestCase):
    def test_instructions(self):
        self.assertEqual(g.PROMPT_VERSION, "recruiter-16")
        for term in ("Never invent", "edit_limit", "priority_ids", "team credit", "skills", "plain text",
                     "45–65 words", "25–35 words", "bullet count", "including unchanged rows",
                     "label-only fixes", "required qualifications first", "silently review",
                     "PROFESSIONAL RESUME WRITING STANDARDS", "Avoid repeating opening verbs"):
            self.assertIn(term, g.INSTRUCTIONS)

    def test_candidate_examples_removed(self):
        for term in ("Before:", "After:", "FlashTix", "Redis Lua", "5,000+", "40%",
                     "document generation workflows", "ticketing platform"):
            self.assertNotIn(term.lower(), g.INSTRUCTIONS.lower())

    def test_single_request_keeps_examples_out_of_evidence(self):
        original = "Responsible for reviewing inventory reports."
        profile = import_text("Example Candidate\nExperience\nAnalyst | Example Co | Jan 2024 - Dec 2025\n- " + original)
        _, _, data = g.prepare(profile, "Inventory analyst reviewing inventory reports.")
        with patch.object(g.ai_gateway, "generate") as gateway:
            g.generate(data, redis=None, owner="test", dispatch=None)
        gateway.assert_called_once()
        request = gateway.call_args.kwargs
        self.assertEqual(request["instructions"], g.INSTRUCTIONS)
        self.assertEqual(request["payload"]["experience"][0]["points"], [[0, original]])
        self.assertEqual(request["payload"]["edit_limit"], 1)
        self.assertEqual(set(request["response_schema"].model_fields), {"summary", "edits", "skills"})
        schema = schema_for(request["response_schema"])["properties"]
        self.assertEqual(set(schema["edits"]["items"]["properties"]), {"id", "text"})
        self.assertEqual(set(schema["skills"]["items"]["properties"]), {"id", "category", "text"})
        self.assertEqual(set(schema["skills"]["items"]["required"]), {"id", "text"})
        self.assertNotIn("parser", request)

    def test_category_only_change_and_exact_no_op(self):
        tools = "JUnit, Mockito, Spring Security, JWT"
        for raw in (False, True):
            with self.subTest(raw=raw):
                profile = import_text(f"Alex Example\nSkills\nAI & Machine Learning: {tools}\nLanguages: Java")
                if raw:
                    profile["warnings"] = ["Uncertain layout"]
                args = g.prepare(profile, "Java Backend Developer")
                row_id = args[2]["skills"][0][0]
                change = dict(id=row_id, text=tools)
                for category in ("", "AI & Machine Learning"):
                    same = g.apply_proposal(*args, g.Changes(summary="", edits=[], skills=[dict(change, category=category)]))
                    self.assertEqual(same["mode"], "no_changes")
                updated = dict(change, category="Testing & Security")
                result = g.apply_proposal(*args, g.Changes(summary="", edits=[], skills=[updated]))
                self.assertEqual(result["skill_edits"], 1)
                if raw:
                    self.assertEqual(result["resume"]["source_sections"][0]["lines"],
                                     ["Testing & Security: " + tools, "Languages: Java"])
                else:
                    self.assertEqual(result["resume"]["skills"][0], {"name": "Testing & Security", "value": tools})

    def test_skill_ids_and_plain_labels(self):
        args = g.prepare(import_text("Alex Example\nSkills\nData: SQL, Excel"), "Analyst")
        row = dict(id=0, category="Reporting", text="Excel, SQL")
        result = g.apply_proposal(*args, g.Changes(summary="", edits=[], skills=[row, row]))
        self.assertEqual(result["skill_edits"], 1)
        with self.assertRaisesRegex(HTTPException, "no usable edits"):
            g.apply_proposal(*args, g.Changes(summary="", edits=[], skills=[dict(row, id=9)]))
        for label in ("Tools\nOther", "<script>alert(1)</script>", r"\input{file}"):
            with self.assertRaises(HTTPException):
                g.apply_proposal(*args, g.Changes(summary="", edits=[], skills=[dict(row, category=label)]))

    def test_name_only_skill_becomes_a_labeled_group(self):
        profile = import_text('{"skills":[{"name":"Excel, SQL"}]}')
        args = g.prepare(profile, "Business Analyst")
        proposal = g.Changes(summary="", edits=[], skills=[dict(id=0, category="Analytics", text="SQL, Excel")])
        result = g.apply_proposal(*args, proposal)
        self.assertEqual(result["resume"]["skills"], [{"name": "Analytics", "value": "SQL, Excel"}])

    def test_raw_sections_keep_headings_and_skill_categories(self):
        profile = import_text("Alex Example\nSummary\nOriginal summary here.\nSkills\nLanguages: Java, SQL\n"
                              "Projects\nPortal | Java\n- Built a portal.")
        profile["warnings"] = ["Uncertain layout"]
        resume, sources, data = g.prepare(profile, "Software Developer")
        result = g.apply_proposal(resume, sources, data, g.Changes(
            summary="New summary.", edits=[g.Rewrite(id=sources.index("- Built a portal."), text="New wording.")],
            skills=[g.Rewrite(id=data["skills"][0][0], text="SQL, Java")]))
        sections = {section["heading"]: section["lines"] for section in result["resume"]["source_sections"]}
        self.assertEqual(sections["Summary"], ["New summary."])
        self.assertEqual(sections["Skills"], ["Languages: SQL, Java"])
        self.assertEqual(sections["Projects"], ["Portal | Java", "New wording."])

    def test_mixed_positions_and_diagnostics(self):
        import json
        profile = import_text(json.dumps({
            "experience": [{"role": "Developer", "company": "Example", "startDate": "2020", "endDate": "2022",
                            "descriptionPoints": [f"Built API {i}." for i in range(12)]}],
            "skills": [{"name": f"Group {i}", "value": f"Skill {i}"} for i in range(6)]}))
        for bad in (False, True):
            rows = [dict(id=i, text=f"Implemented API {i}.") for i in range(12)]
            skills = [dict(id=i, category=f"Tools {i}", text=f"Skill {i}") for i in range(6)]
            if bad:
                rows[-1]["id"] = 48
                skills.extend([dict(id=6, text="Unknown"), dict(id=0, text=None), {"id": True}, None])
            proposal = g.Changes.model_validate_json(json.dumps(dict(edits=rows, skills=skills, summary="")))
            with g.telemetry.baseline("tailor") as stats:
                result = g.apply_proposal(*g.prepare(profile, "Developer"), proposal)
            self.assertEqual((result["accepted_edits"], result["skill_edits"]), (12 - bad, 6))
            self.assertEqual(result["resume"]["experience"][0]["descriptionPoints"],
                             [f"Implemented API {i}." if not bad or i != 11 else "Built API 11." for i in range(12)])
            self.assertEqual(stats.values["invalid_bullet_ids_count"], int(bad))
            self.assertEqual(stats.values["invalid_skill_ids_count"], int(bad))
            self.assertEqual(stats.values["original_rows_retained"], int(bad))
            self.assertEqual(stats.fields["merge_status"], "partial" if bad else "applied")

    def test_conflicts_are_local_and_order_independent(self):
        profile = import_text("Alex Example\nSkills\nAI: JUnit\nTools: Git, SQL\nProjects\nPortal | Java\n"
                              "- Built a portal.\n- Wrote tests.")
        edits = [dict(id=0, text=t) for t in ("First", "Second", "First")]
        edits += [dict(id=1, text="Tested the portal.")] * 2
        skills = [dict(id=0, category="Testing"), dict(id=0, text="JUnit", category="Testing"),
                  dict(id=1, text="SQL, Git"), dict(id=1, text="SQL")]
        proposal = g.Changes(edits=edits, skills=skills, summary=None)
        result = g.apply_proposal(*g.prepare(profile, "Java"), proposal)
        self.assertEqual(result["resume"]["projects"][0]["descriptionPoints"], ["Built a portal.", "Tested the portal."])
        self.assertEqual(result["resume"]["skills"], [dict(name="Testing", value="JUnit"),
                                                     dict(name="Tools", value="Git, SQL")])
        self.assertEqual((result["accepted_edits"], result["skill_edits"]), (1, 1))

    def test_summary_survives_unusable_rows(self):
        profile = import_text("Alex Example\nSkills\nLanguages: Java")
        for edits in ([], [dict(id=0, text="No bullet at zero")]):
            result = g.apply_proposal(*g.prepare(profile, "Java"), g.Changes(
                edits=edits, summary="Java developer.", skills=[dict(id=0, text=None)]))
            self.assertEqual(result["resume"]["summary"], "Java developer.")
            self.assertEqual(result["resume"]["skills"][0]["value"], "Java")
