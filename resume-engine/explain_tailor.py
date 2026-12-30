"""Offline synthetic test pairs only. Run python explain_tailor.py and pipe JSON lines.

Input objects have source and rewrite strings, with optional context and job.
Output contains only rule names and counts. No files, credentials, provider or
database are used. Do not pipe candidate records into this development tool.
"""
import json
import sys

from app.services.tailor.alignment import improvement, job_weights
from app.services.tailor.validation import edit_reason, protect_bullet


def explain(source, rewrite, context="", job=""):
    proof = protect_bullet(source, context)
    reason = edit_reason(source, rewrite, protected=proof)
    quality = 0 if reason else improvement(source, rewrite, job_weights(job))
    return dict(stage="facts" if reason else "quality" if not quality else "verified",
                rule=reason or ("unnecessary" if not quality else "passed"),
                source_claims=len(proof.claims), measurements=len(proof.amounts),
                tools=len(proof.names), quality_gain=quality)


if __name__ == "__main__":
    for line in sys.stdin:
        try:
            pair = json.loads(line)
            if not isinstance(pair, dict) or not all(isinstance(s, str) for s in pair.values()):
                raise ValueError
            print(json.dumps(explain(**pair)))
        except (ValueError, TypeError, RecursionError):
            print('{"rule":"invalid_synthetic_pair"}')
