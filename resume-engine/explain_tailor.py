"""Offline diagnostics for synthetic data. Excluded from the production Docker image.

Pipe JSON lines with source/rewrite, or pass --fixture with a JSON file containing
resume, job and response. Detailed reports contain plain text. Never use real PII.
"""
import argparse
from collections import Counter
from dataclasses import asdict
import json
from pathlib import Path
import re
import sys
from unittest.mock import patch

from app.services.tailor import generation as g, telemetry, validation as v
from app.services.tailor.alignment import improvement, job_weights
from app.services.tailor.ingest import import_text
from app.services.tailor.validation import edit_reason, protect_bullet


def explain(source, rewrite, context="", job=""):
    proof = protect_bullet(source, context)
    reason = edit_reason(source, rewrite, protected=proof)
    quality = 0 if reason else improvement(source, rewrite, job_weights(job))
    return dict(stage="facts" if reason else "quality" if not quality else "verified",
                rule=reason or ("unnecessary" if not quality else "passed"),
                source_claims=len(proof.claims), measurements=len(proof.amounts),
                tools=len(proof.names), quality_gain=quality)


def differences(old, new):
    def anchors(proof):
        return {term for claim in proof.claims for term in claim.anchors}
    changes = dict(missing_terms=sorted(anchors(old) - anchors(new)),
                   added_terms=sorted(anchors(new) - anchors(old)),
                   lost_metrics=list((Counter(old.amounts) - Counter(new.amounts)).elements()),
                   new_metrics=list((Counter(new.amounts) - Counter(old.amounts)).elements()),
                   missing_tools=sorted(old.names - new.names), new_tools=sorted(new.names - old.names))
    # Alignment here explains differences only. The production matcher decides.
    for candidate in new.claims:
        if not old.claims:
            break
        prior = max(old.claims, key=lambda c: (c.action == candidate.action,
                                               len(c.anchors & candidate.anchors)))
        changed = [field for field in ("action", "endpoints", "versions", "parallel",
                                       "parent", "recipient", "scope", "negated")
                   if getattr(prior, field) != getattr(candidate, field)]
        if changed:
            changes.setdefault("claim_differences", []).append((prior.text, candidate.text, changed))
    return {key: value for key, value in changes.items() if value}


def failure(proof, candidate, reason):
    if reason in ("none", "unchanged", "unnecessary"):
        return {"none": None, "unchanged": "wording", "unnecessary": "improvement"}[reason]
    if reason in ("invalid_id", "limit", "protected", "anchor"):
        return "apply_proposal"
    if v.metric_reason(proof.source, candidate.source) == reason:
        return "metric_reason"
    if v.claim_reason(proof.source, candidate.source, bullet=True) == reason:
        return "claim_reason"
    if reason == "missing_technology" or bool(v.NEGATION.search(proof.source)) != bool(v.NEGATION.search(candidate.source)):
        return "edit_reason"
    if len(proof.claims) == len(candidate.claims) == 1 and v.object_difference(
            proof.claims[0], candidate.claims[0], False) == reason:
        return "object_difference"
    return "relationship_reason"


def diagnose(case, proposal=None, *, pdf_path=None):
    profile = import_text(case["resume"])
    resume, sources, data = g.prepare(profile, case["job"])
    if proposal is None:
        response = case["response"]
        proposal = g.parse_proposal(response if isinstance(response, str) else json.dumps(response))
    raw = "lines" in data
    original = (" ".join(sources[i] for i in g.raw_summary_rows(sources)) if raw
                else resume.get("summary") or "")
    proofs = data["alignment"]["protected"]
    accepted = {}
    arrange = g.arrange_entries

    def capture(resume, sources, raw, edits, *args):
        accepted.update(edits)
        return arrange(resume, sources, raw, edits, *args)

    trace = []
    record = telemetry.edit_decision

    def capture_decision(*args, **kwargs):
        record(*args, **kwargs)
        trace.append(stats.fields["edit_decisions"].pop())

    with telemetry.baseline("tailor") as stats, patch.object(g, "arrange_entries", capture), \
            patch.object(telemetry, "edit_decision", capture_decision):
        try:
            document = g.apply_proposal(resume, sources, data, proposal)
            mode = "verified"
        except g.NoImprovement as error:
            document = error.document
            mode = "verified_partial" if document else "local"
            if not document:
                document = g.local_match(profile, case["job"], prepared=(resume, sources, data))
    if pdf_path:
        from base64 import b64decode
        from app.services.tailor.contracts import TailorRequest
        from app.services.tailor.service import render
        request = TailorRequest(resume_text=case["resume"], job_description=case["job"])
        export = render(document, request)
        pdf_path.write_bytes(b64decode(export["pdf_base64"]))
    decisions = iter(trace)
    edits = []
    seen = set()
    for edit in proposal.edits:
        i = edit.id
        if i in seen or not 0 <= i < len(sources) or len(seen) >= data["edit_limit"]:
            source = sources[i] if 0 <= i < len(sources) else None
            edits.append(dict(id=i, original=source, proposed=edit.text, accepted=False,
                              final=accepted.get(i, source), recovery="skipped",
                              reason="limit" if len(seen) >= data["edit_limit"] else "invalid_id",
                              failed_function="apply_proposal"))
            continue
        result = next(decisions, None)
        if result is None or result["id"] != i:
            raise ValueError("Incomplete decision trace")
        if result["accepted"]:
            seen.add(i)
        source = sources[i]
        proof = proofs.get(i) or protect_bullet(source)
        replacement = source.replace(edit.anchor, edit.text, 1) if edit.anchor else edit.text
        changed = protect_bullet(v.claim_language(replacement, proof.ticket_inventory))
        edits.append(dict(**result, original=source, proposed=edit.text,
                          original_facts=asdict(proof), proposed_facts=asdict(changed),
                          differences=differences(proof, changed),
                          failed_function=failure(proof, changed, result["reason"]),
                          final=accepted.get(i, source)))
    evidence = g.resume_evidence(data)
    sentences = []
    proposed_sentences = re.split(r"(?<=[.!?])\s+", proposal.summary.strip()) if proposal.summary.strip() else []
    for index, sentence in enumerate(proposed_sentences):
        supported = v.safe_summary(evidence, sentence) or any(
            not edit_reason(p.source, sentence, protected=p) for p in proofs.values())
        unknown = set(v.professional_terms(sentence)) - set(v.professional_terms(evidence)) - v.SUMMARY_WORDS
        quality = ("sentence_limit" if index >= 8 else "generic" if g.GENERIC_SUMMARY.search(sentence)
                   else "duplicate" if sentence in proposed_sentences[:index]
                   else "length" if len(sentence.split()) > 75 else None)
        sentences.append(dict(sentence=sentence, supported=supported, quality_rejection=quality,
                              unsupported_terms=sorted(unknown) if not supported else [],
                              failed_check=None if supported else v.metric_reason(evidence, sentence, True)
                              or v.claim_reason(evidence, sentence) or "safe_summary: no matching source claim"))
    final = document["resume"].get("summary") or original
    if raw and stats.values["summary_accepted"] and g.raw_summary_rows(sources):
        final = accepted[g.raw_summary_rows(sources)[0]]
    for check in sentences:
        check["retained"] = check["sentence"] in final
    return dict(mode=mode, edits=edits, summary=dict(original=original, proposed=proposal.summary,
                sentences=sentences, final=final, source=stats.fields["summary_source"],
                decision=stats.fields["summary_rejection"]),
                counts={k: stats.values[k] for k in ("proposed_edits", "unchanged_edits",
                        "accepted_edits", "rejected_edits", "recovered_edits", "summary_accepted")})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--fixture", type=Path, help="Single anonymized JSON file")
    inputs.add_argument("--case", choices=("java", "data", "mechanical", "financial", "project", "operations"))
    args = parser.parse_args()
    if args.fixture or args.case:
        path = args.fixture or Path(__file__).parent / "tests/tailor_replay.json"
        case = json.loads(path.read_text(encoding="utf-8-sig"))
        if args.case:
            case = case[args.case]
        print(json.dumps(diagnose(case), indent=2, default=lambda s: sorted(s, key=str)))
        return
    for line in sys.stdin:
        try:
            pair = json.loads(line)
            if not isinstance(pair, dict) or not all(isinstance(s, str) for s in pair.values()):
                raise ValueError
            print(json.dumps(explain(**pair)))
        except (ValueError, TypeError, RecursionError):
            print('{"rule":"invalid_synthetic_pair"}')


if __name__ == "__main__":
    main()
