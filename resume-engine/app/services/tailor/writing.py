"""Select guidance locally. Examples of industry language are never evidence."""
import json
from pathlib import Path
import re

from .requirements import TERM_PATTERNS

PROFILES = json.loads(Path(__file__).with_name("writing_profiles.json").read_text(encoding="utf-8"))


def guidance(report):
    title = report.job_title or ""
    context = " ".join(match.requirement.excerpt for match in report.requirements)
    def score(key):
        signals = PROFILES[key]["signals"].split(",")
        return max(5 * bool(re.search(r"\b" + signal + r"\b", title, re.I))
                   + bool(re.search(r"\b" + signal + r"\b", context, re.I))
                   for signal in signals) + 2 * (key in report.domains)
    key = max(PROFILES, key=score)
    if not score(key):
        return ""
    profile = PROFILES[key]
    return key + " convention, only if evidenced: " + ", ".join(
        value for field, value in profile.items() if field != "signals")


def optimize_skills(rows, matches):
    """Normalize only entire, unqualified skill labels. Preserve free-form qualifiers."""
    required = {m.requirement.term for m in matches if m.requirement.priority == "required"
                and m.status in {"explicit", "equivalent"}}
    # Deduplicate by canonical term, display an evidenced alias used in the JD.
    labels = {}
    for match in matches:
        term = match.requirement.term
        if term in required:
            for name, pattern in TERM_PATTERNS.get(term, []):
                if pattern.search(match.requirement.excerpt) and any(
                        pattern.fullmatch(s.strip()) for row in rows for s in (row.get("value") or "").split(",")):
                    labels[term] = name
                    break
    categories = {
        "Languages": {"Python", "Java", "C", "C#", "C++", "JavaScript", "R", "SQL"},
        "Databases": {"PostgreSQL", "MySQL", "Redis"},
        "Cloud and infrastructure": {"AWS", "Kubernetes", "Docker"},
    }
    grouped = {}
    seen = set()
    for row in rows:
        label = row.get("name") or "Skills"
        value = row.get("value") or ""
        if not value or re.search(r"[();:]|\b(?:learning|exposure|familiar|without|no|not|basic|advanced)\b", value, re.I):
            return rows
        for raw in value.split(","):
            item = raw.strip()
            if not item:
                continue
            term = next((term for term, patterns in TERM_PATTERNS.items()
                         if any(pattern.fullmatch(item) for _, pattern in patterns)), item)
            group = label
            if label.casefold() in {"skills", "technical skills"}:
                group = next((k for k, values in categories.items() if term in values), label)
            key = (group, term.casefold())
            if key not in seen:
                grouped.setdefault(group, []).append(term)
                seen.add(key)
    return [{"name": name, "value": ", ".join(labels.get(t,t) for t in sorted(terms, key=lambda term: term not in required))}
            for name, terms in sorted(grouped.items(), key=lambda row: not required.intersection(row[1]))] or rows
