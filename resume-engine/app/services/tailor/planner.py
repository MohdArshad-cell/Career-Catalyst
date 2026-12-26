"""Rank original content locally and bound the evidence considered for later rewriting."""
from copy import deepcopy
from math import ceil
import re

from .matching import PRIORITY, match_requirement

SUPPORTED = {"explicit", "equivalent"}


def prioritize(resume, match_contents):
    prioritized = deepcopy(resume)
    changes = []

    def reorder(items, score, label):
        reordered = sorted(items, key=score, reverse=True)
        if reordered != items:
            changes.append(label)
        return reordered

    for section in ("experience", "projects"):
        entries = prioritized.get(section) or []
        for entry in entries:
            entry["descriptionPoints"] = reorder(
                entry.get("descriptionPoints") or [],
                lambda text: match_contents(text, "bullet"),
                f"Prioritized bullets within {entry.get('company') or entry.get('name')}.",
            )
        if section == "projects":
            prioritized[section] = reorder(
                entries,
                lambda entry: sum(match_contents(text, "bullet") for text in entry["descriptionPoints"])
                + match_contents(entry.get("tech_stack") or "", "practice"),
                "Prioritized projects.",
            )
    if prioritized.get("skills"):
        prioritized["skills"] = reorder(
            prioritized["skills"],
            lambda item: match_contents(item.get("value") or "", "skill"),
            "Prioritized existing skills.",
        )
    return prioritized, changes


def rewrite_candidates(matches, facts, input_budget, output_budget, employment_months=None):
    """Return source bullets that fit a conservative evidence and patch budget."""
    bullets = [fact for fact in facts if fact.kind == "bullet"]
    by_id = {fact.id: fact for fact in bullets}
    scores = {}
    for match in matches:
        if match.status in SUPPORTED and match.source_id in by_id:
            scores[match.source_id] = scores.get(match.source_id, 0) + PRIORITY[match.requirement.priority]

        elif (match.status == "partial" and match.source_id in by_id and match.phrase is None
              and match.requirement.category == "responsibility"):
            # Context may select an original bullet. It cannot authorize a new claim.
            scores.setdefault(match.source_id, 1)

    # A skills section or an earlier job may have won the first evidence tie.
    # Retrieve additional eligible bullets only for already supported requirements.
    for match in matches:
        if match.status not in SUPPORTED or match.requirement.category == "seniority":
            continue
        for fact in bullets:
            if fact.id != match.source_id and match_requirement(match.requirement, [fact]).status in SUPPORTED:
                scores[fact.id] = scores.get(fact.id, 0) + PRIORITY[match.requirement.priority]

    # Seniority guides breadth only when it is supported by parsed employment dates.
    target = 8 if employment_months is None or employment_months < 12 else (
        12 if employment_months < 36 else 16 if employment_months < 84 else ceil(len(bullets) * 0.45)
    )
    length_limit = min(len(bullets), max(6, target), 32)
    def priority(identifier):
        source = by_id[identifier]
        text = source.text_value or source.text
        weak_opening = bool(re.match(r"(?i)^(?:worked on|responsible for|helped with|tasked with)\b", text))
        return scores[identifier], bool(source.metrics), weak_opening

    remaining_output = output_budget
    selected = []
    for source_id in sorted(scores, key=priority, reverse=True):
        if len(selected) >= length_limit:
            break
        fact = by_id[source_id]
        # Include per-edit schema/evidence overhead. Final serialized request must be
        # checked again before dispatch by the quota admission layer.
        cost = len((fact.text_value or fact.text).encode("utf-8")) + 100
        output_cost = max(140, ceil(cost / 2) + 45)
        if cost <= input_budget and output_cost <= remaining_output:
            remaining_output -= output_cost
            selected.append(fact)
            input_budget -= cost
    return selected
