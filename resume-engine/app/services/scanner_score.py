"""Transparent, local ATS rubric. Keep job coverage separate from extraction confidence."""
import re
from collections import defaultdict

from .scanner_match import canonical, concepts

DIMENSIONS = {
    "skills": ("Required skills", 35),
    "duties": ("Responsibilities", 25),
    "experience": ("Relevant experience", 15),
    "preferred": ("Preferred qualifications", 10),
    "education": ("Education and certifications", 5),
    "readability": ("Readability and structure", 10),
}
CREDIT = {"matched": 1, "partial": .5, "missing": 0, "unclear": 0}


def dimension(item):
    if item["priority"] == "preferred":
        return "preferred"
    if item["basis"] == "credential":
        return "education"
    if item["basis"] == "duration":
        return "experience"
    if item["section"] == "duties":
        return "duties"
    if item["basis"] == "work":
        if re.search(r"\b(?:experience|background|track record|previously)\b", item["jd_quote"], re.I):
            return "experience"
        return "duties"
    return "skills"


def unique_criteria(items):
    """One vote for a repeated capability even when a duty uses different wording."""
    kept = {}
    for row in items:
        terms = []
        for term in row["terms"]:
            name = canonical(term)
            words = concepts(name)
            terms.append(tuple(sorted(words)) if words else (name,))
        # A duration or credential has independent meaning even for the same tool.
        key = (row["basis"] if row["basis"] in {"duration", "credential"} else "", tuple(sorted(terms)))
        prior = kept.get(key)
        if not prior or (row["weight"], row["basis"] == "work") > (prior["weight"], prior["basis"] == "work"):
            kept[key] = row
    return list(kept.values())


def structure(evidence, health):
    counts = health["counts"]
    total = counts["bullets"]
    signals = {
        "Work or project section": int(bool(evidence.sections & {"experience", "projects"})),
        "Recognized bullets": int(bool(total)),
        "Clear section boundaries": int(not evidence.uncertain),
    }
    if total:
        signals.update({"Concise bullets": counts["concise"] / total,
                        "Direct openings": counts["direct"] / total,
                        "Distinct wording": counts["distinct"] / total})
    return sum(signals.values()) / len(signals)


def weighted_score(items, evidence, health):
    groups = defaultdict(list)
    for item in items:
        item.update(dimension=dimension(item), weight=0, points=0)
        if item["status"] != "unclear":
            groups[item["dimension"]].append(item)
    available = sum(DIMENSIONS[key][1] for key in groups)
    if not available:
        return [], None
    cards = []
    total = 0
    for key, (label, base) in DIMENSIONS.items():
        rows = groups[key]
        if key == "readability":
            weight = base
            ratio = structure(evidence, health)
        elif rows:
            weight = base * 90 / available
            ratio = sum(CREDIT[r["status"]] for r in rows) / len(rows)
            for row in rows:
                share = weight / len(rows)
                row.update(weight=round(share, 3), points=round(share * CREDIT[row["status"]], 3))
        else:
            continue
        total += weight * ratio
        cards.append(dict(key=key, label=label, weight=round(weight, 2), score=round(100 * ratio),
                          earned=round(weight * ratio, 2), count=len(rows)))
    return cards, int(round(total, 8) + .5)


def overview(items, gaps, evidence, incomplete, unreviewed):
    scored = [r for r in items if r["weight"]]
    lines = len({r["jd_quote"] for r in scored})
    unresolved = len(items) - len(scored) + len(unreviewed)
    reasons = []
    if incomplete:
        reasons.append("Some job criteria could only be checked locally or could not be verified.")
    if evidence.uncertain or not evidence.bullets or evidence.date_issues:
        reasons.append("Review the extracted sections and work examples.")
    if not any(r["priority"] == "required" for r in scored):
        reasons.append("No mandatory criteria could be scored.")
    if lines < 3:
        reasons.append("Few distinct job requirements were available.")
    if unresolved:
        reasons.append(f"{unresolved} item(s) need manual review.")
    level = "Limited" if not scored or incomplete or lines < 2 else "Moderate" if reasons else "High"
    strengths = [r["label"] for r in scored if r["status"] == "matched"
                 and len(r["label"]) <= 52 and r["priority"] == "required"]
    if not strengths:
        strengths = [r["label"] for r in scored if r["status"] == "matched" and len(r["label"]) <= 52]
    required = [r for r in gaps if r["priority"] == "required"]
    summary = []
    if strengths:
        summary.append("Documented strengths include " + ", ".join(strengths[:3]) + ".")
    if required:
        partial = [r["label"] for r in required if r["status"] == "partial"]
        absent = [r["label"] for r in required if r["status"] == "missing"]
        if partial:
            summary.append("Clarify your role or scope for " + ", ".join(partial[:2]) + ".")
        if absent:
            summary.append("No direct evidence was found for " + ", ".join(absent[:3]) + ".")
    elif any(r["priority"] == "required" for r in scored):
        summary.append("All scored mandatory criteria have supporting evidence.")
        if gaps:
            summary.append("One preference to check is " + gaps[0]["label"] + ".")
    elif scored:
        summary.append("Only preferences could be scored. Check the mandatory qualifications.")
    else:
        summary.append("There is too little information for a role assessment.")
    return dict(confidence=level, reasons=reasons, assessment=" ".join(summary))
