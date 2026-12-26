"""Evaluate locally labelled resume/JD fixtures without provider calls or raw output.

Run from resume-engine with python -m tests.tailor_release_evaluation FIXTURES.
Alternatively set PYTHONPATH to the app root and invoke this script directly.
Input is JSONL with domain, split, resume, job_description and supported_terms fields.
"""
import argparse
import json
from statistics import median
from time import perf_counter
from pathlib import Path

from app.services.tailor.ingest import import_text
from app.services.tailor.matching import match_requirements
from app.services.tailor.planner import SUPPORTED
from app.services.tailor.requirements import extract_requirements


def evaluate(rows, *, timing=False):
    totals = {"pairs": 0, "review_required": 0, "true_positive": 0,
              "reported_support": 0, "labelled_support": 0}
    latencies = []
    for row in rows:
        started = perf_counter()
        totals["pairs"] += 1
        expected = {term.casefold() for term in row["supported_terms"]}
        totals["labelled_support"] += len(expected)
        profile = import_text(row["resume"])
        if profile["warnings"]:
            totals["review_required"] += 1
            latencies.append((perf_counter() - started) * 1000)
            continue
        matches = match_requirements(extract_requirements(row["job_description"]), profile["facts"])
        reported = {match.requirement.term.casefold() for match in matches if match.status in SUPPORTED}
        totals["true_positive"] += len(reported & expected)
        totals["reported_support"] += len(reported)
        latencies.append((perf_counter() - started) * 1000)
    return {
        **totals,
        **({"median_local_analysis_ms": round(median(latencies), 3),
            "p95_local_analysis_ms": round(sorted(latencies)[max(0, (len(latencies) * 95 + 99) // 100 - 1)], 3)}
           if timing and latencies else {}),
        "precision": totals["true_positive"] / totals["reported_support"] if totals["reported_support"] else None,
        "recall": totals["true_positive"] / totals["labelled_support"] if totals["labelled_support"] else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixtures", type=Path)
    parser.add_argument("--held-out", action="store_true", help="Evaluate the reserved final fixtures.")
    args = parser.parse_args()
    rows = [json.loads(line) for line in args.fixtures.read_text(encoding="utf-8").splitlines() if line.strip()]
    split = "held_out" if args.held_out else "development"
    selected = [row for row in rows if row["split"] == split]
    grouped = {domain: evaluate(row for row in selected if row["domain"] == domain)
               for domain in dict.fromkeys(row["domain"] for row in selected)}
    totals = evaluate(selected, timing=True)
    print(json.dumps({"split": split, "overall": totals, "by_domain": grouped}, indent=2))


if __name__ == "__main__":
    main()
