"""Offline checks for the instructions actually sent to the Tailor gateway."""
from unittest import TestCase
from unittest.mock import patch

from app.services.tailor import generation as g
from app.services.tailor.ingest import import_text


class TailorPrompt(TestCase):
    def test_instructions(self):
        for term in ("Never invent", "edit_limit", "priority_ids", "team credit", "skills", "plain text"):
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
        self.assertNotIn("parser", request)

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
