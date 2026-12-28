"""Small local relevance signals for one structured generation and its value check."""
from collections import Counter
import re

from .validation import terms, metrics

WEAK = re.compile(r"^(?:[-*•▪]\s*)?(?:i\s+)?(?:was\s+)?(?:responsible for|worked on|tasked with|"
                  r"in charge of|duties included|involved in)\b", re.I)
JOBS = re.compile(r"\b(?:must|required|mandatory|essential|minimum|responsibilities|you will)\b", re.I)
PREFERRED = re.compile(r"\b(?:preferred|optional|bonus|nice to have|plus)\b", re.I)
STOP = set("job candidate role work team working years year experience ability strong knowledge skills "
           "required requirements responsibilities must preferred degree looking will you our".split())


def job_weights(job):
    """Prioritize recurring requirements. Keep employer wishes out of the evidence."""
    weights = Counter()
    weight = 2
    for line in job.splitlines():
        if not line.strip():
            continue
        if PREFERRED.search(line):
            weight = 1
        elif JOBS.search(line):
            weight = 3
        elif line.endswith(":"):
            weight = 2
        for word in terms(line):
            if word not in STOP and not word.isdigit():
                weights[word] += weight
    return {word: min(value, 8) for word, value in weights.items()}


def relevance(text, weights):
    return sum(weights.get(term, 0) for term in set(terms(text)))


def priorities(data, sources, evidence):
    """Pass only indices and supported terms. Missing requirements are never resume facts."""
    weights = job_weights(data["job"])
    available = set(terms(evidence))
    ranked = sorted(weights, key=weights.get, reverse=True)
    scores = []
    for i, source in enumerate(sources):
        score = relevance(source, weights)
        if score:
            scores.append((i, score + 2 * bool(metrics(source)) + 2 * bool(WEAK.search(source))))
    scores.sort(key=lambda pair: -pair[1])
    return {"priority_ids": [i for i, _ in scores[:min(16, data["edit_limit"])]],
            "matched": [word for word in ranked if word in available][:10],
            "unsupported": [word for word in ranked if word not in available][:6]}


def improvement(source, text, weights):
    """Score evidence visibility and clarity, excluding synonyms and cosmetics."""
    before, after = terms(source), terms(text)
    if not after:
        return 0
    if WEAK.match(source) and not WEAK.match(text) and re.match(r"(?i)^(?:\w+ed|built|led|cut|wrote|won)\b", text):
        return 2
    if before == after:
        return 0
    if (metrics(source) and re.search(r"\d", text) and
            re.search(r"\d", source).start() - re.search(r"\d", text).start() >= 12):
        return 2
    if sum(weights.get(w, 0) for w in set(after[:6])) > sum(weights.get(w, 0) for w in set(before[:6])):
        return 1
    if len(source.split()) - len(text.split()) >= 3 or (
            re.search(r"\b(?:was|were)\s+\w+ed\b", source, re.I)
            and not re.search(r"\b(?:was|were)\s+\w+ed\b", text, re.I)):
        return 1
    return 0


def enough_value(eligible, gains, summary_gain, weights):
    """A substantial aligned summary can stand alone. Scale smaller edits with opportunity."""
    if summary_gain >= 3:
        return True
    total = sum(gains) + summary_gain
    opportunities = len(eligible)
    if not opportunities:
        return False
    long_resume = opportunities >= 8 or sum(map(len, eligible)) >= 1000
    # If most bullets are already specific, active and relevant, one cosmetic
    # reordering elsewhere should not justify the full price.
    aligned = sum(not WEAK.match(row) and relevance(row, weights) > 0 for row in eligible)
    if long_resume or (opportunities >= 4 and aligned >= opportunities * .75):
        return total >= 3 and len(gains) + bool(summary_gain) >= 2
    return total >= (2 if opportunities >= 4 else 1)
