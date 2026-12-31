"""Hand-written responses. No inference, quota reset or live credentials."""
import json
from pathlib import Path
from unittest import TestCase

from app.services.ai_gateway import registry
from compare_tailor import comparison_settings
from explain_tailor import diagnose
from test_tailor_stability import workflow


CASES = json.loads(Path(__file__).with_name("tailor_replay.json").read_text(encoding="utf8"))


class IndependentRewrites(TestCase):
    def test_exports(self):
        from app.services.tailor.export_checks import normalize
        for name, case in CASES.items():
            with self.subTest(name=name), workflow() as env:
                env.provider.return_value.text = json.dumps(case["response"])
                result = env.submit(resume_text=case["resume"], job_description=case["job"])
                pdf = normalize(env.read_pdf(result))
                self.assertEqual(result["charged_credits"], 3)
                self.assertEqual(env.provider.call_count, 1)
                self.assertIn(normalize(case["response"]["summary"]), pdf)
                for edit in case["response"]["edits"]:
                    self.assertIn(normalize(edit["text"]), pdf)
                from app.services.tailor.generation import prepare
                from app.services.tailor.ingest import import_text
                _, sources, _ = prepare(import_text(case["resume"]), case["job"])
                changed = sum(edit["text"] != sources[edit["id"]] for edit in case["response"]["edits"])
                self.assertEqual(diagnose(case)["bullet_edits"], changed)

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
