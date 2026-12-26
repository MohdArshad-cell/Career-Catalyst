"""Development-only release diagnostics. No provider, network or held-out data access."""
from collections import Counter
import json
from pathlib import Path
from statistics import median
from time import perf_counter

from app.services.tailor.contracts import LocalRequest
from app.services.tailor.local import analyze_tailor
from app.services.tailor.orchestrator import prepare_rewrite
from app.services.tailor.planner import SUPPORTED
from app.services.tailor.rewrite import Patch
from app.services.tailor.validation import approved_text, merge_verified, verify_patch
from app.services.tailor.semantics import similarity

DEVELOPMENT = Path(__file__).parent / "fixtures/tailor/full_development.jsonl"


def cases():
    return [json.loads(line) for line in DEVELOPMENT.read_text(encoding="utf-8").splitlines()]


def evaluate(rows):
    total = Counter()
    analysis, retrieval, prompt_bytes, words = [], [], [], []
    for row in rows:
        start = perf_counter()
        request = LocalRequest(resume_text=row["resume"], job_description=row["job_description"])
        reqs, profile, facts, report, _ = analyze_tailor(request, None, "fixture")
        analysis.append((perf_counter() - start) * 1000)
        total["pairs"] += 1
        total["review"] += int(bool(profile["warnings"]))
        expected = {(priority, value.casefold()) for priority in ("required", "preferred")
                    for value in row[priority + "_terms"]}
        extracted = {(req.priority, req.term.casefold()) for req in reqs if req.priority in {"required", "preferred"}}
        total["qualified_extracted"] += len(extracted)
        total["qualified_expected"] += len(expected)
        total["qualified_correct"] += len(expected & extracted)
        support = {term.casefold() for term in row["supported_terms"]}
        found = {m.requirement.term.casefold() for m in report.requirements
                 if m.status in SUPPORTED and m.requirement.priority in {"required", "preferred"}}
        total["expected_support"] += len(support)
        total["found_support"] += len(found)
        total["correct_support"] += len(support & found)
        task = next((m for m in report.requirements if m.requirement.excerpt == row["responsibility"]), None)
        total["context_correct"] += int(task is not None and task.source_text == row["related_evidence"])
        bullets = {f.text_value or f.text: f for f in facts if f.kind == "bullet"}
        start = perf_counter()
        scores = {text: similarity(row["responsibility"], text) for text in bullets}
        retrieval.append((perf_counter() - start) * 1000)
        if row["related_evidence"]:
            total["positive_context"] += 1
            total["retrieval_top1"] += max(scores, key=scores.get) == row["related_evidence"]
        prepared = prepare_rewrite(profile["resume"], facts, report)
        if prepared:
            prompt_bytes.append(len(prepared.contents.encode("utf-8")))
        old, new = row["legitimate"]
        source = bullets[old]
        summary, evidence = row["summary"]
        ids = [bullets[text].id for text in evidence]
        patch = Patch.model_validate({
            "bullets": [dict(id=source.id, parent_id=source.parent_id, text=new, evidence_ids=[source.id])],
            "summary": {"text": summary, "evidence_ids": ids},
        })
        accepted, _ = verify_patch(patch, facts, set(ids))
        total["legitimate_accepted"] += source.id in accepted
        total["supported_summary_accepted"] += "summary" in accepted
        patch.summary.text = summary.replace(*row["metric"])
        total["invented_summary_accepted"] += "summary" in verify_patch(patch, facts, set(ids))[0]
        total["changed_metric_accepted"] += approved_text(*row["metric"])
        total["false_ownership_accepted"] += approved_text(*row["false_ownership"])
        patch.bullets[0].parent_id = next(item.parent_id for item in bullets.values()
                                         if item.parent_id != source.parent_id)
        total["cross_parent_accepted"] += source.id in verify_patch(patch, facts, set(ids))[0]
        approved = merge_verified(profile["resume"], facts, accepted)
        def counts(resume):
            return [len(entry["descriptionPoints"]) for k in ("experience", "projects") for entry in resume[k]]
        total["bullet_counts_preserved"] += counts(approved) == counts(profile["resume"])
        words.extend(len(t.split()) for k in ("experience", "projects") for entry in approved[k]
                     for t in entry["descriptionPoints"])
    def timings(values):
        return {"median_ms": round(median(values), 3),
                "p95_ms": round(sorted(values)[(95 * len(values) + 99) // 100 - 1], 3)}
    return {**total, "analysis": timings(analysis), "vector_retrieval": timings(retrieval),
            "median_bullet_words": median(words), "eligible_prompts": len(prompt_bytes),
            "median_payload_bytes": median(prompt_bytes) if prompt_bytes else None}


if __name__ == "__main__":
    print(json.dumps(evaluate(cases()), indent=2))
