"""Small local relevance signals for one structured generation and its value check."""
from collections import Counter
import re

from .validation import NEGATION, OWNERSHIP, TEAM, edit_reason, terms, metrics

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
    # Breaking a dense task/result chain into two complete actions improves
    # readability even when every technical noun remains in its original order.
    if (len(source.split()) >= 18 and ACTION_BREAK.search(text)
            and not ACTION_BREAK.search(source) and not text.endswith("...")):
        return 1
    if (len(source.split()) - len(text.split()) >= 3 and len(text.split()) >= 5
            and re.match(r"(?i)^(?:\w+ed|built|led|cut|wrote|won)\b", text)):
        return 1
    if before == after:
        return 0
    if (metrics(source) and re.search(r"\d", text) and
            re.search(r"\d", source).start() - re.search(r"\d", text).start() >= 12):
        return 2
    if sum(weights.get(w, 0) for w in set(after[:6])) > sum(weights.get(w, 0) for w in set(before[:6])):
        return 1
    if (re.search(r"\b(?:was|were)\s+\w+ed\b", source, re.I)
            and not re.search(r"\b(?:was|were)\s+\w+ed\b", text, re.I)):
        return 1
    return 0


ACTION_BREAK = re.compile(r"[.!?]\s+(?:[A-Z]\w+ed|Built|Cut|Led|Wrote|Won)\s")
RESULT_VERBS = {
    "reducing": "reduced", "cutting": "cut", "improving": "improved", "increasing": "increased",
    "automating": "automated", "optimizing": "optimized", "eliminating": "eliminated",
    "monitoring": "monitored", "integrating": "integrated", "mitigating": "mitigated",
    "ensuring": "ensured", "lifting": "lifted", "serving": "served", "enabling": "enabled",
    "streamlining": "streamlined", "processing": "processed", "preventing": "prevented",
}


def clarify_result(source):
    """Source-only fallback for long action/result sentences. Never used for billing."""
    if (len(source.split()) < 18 or not re.match(r"^(?:[A-Z]\w+ed|Built|Wrote) ", source)
            or any(pattern.search(source) for pattern in (NEGATION, TEAM, OWNERSHIP, ACTION_BREAK))):
        return source
    for split in re.finditer(r", ([a-z]+ing) ", source):
        verb = RESULT_VERBS.get(split[1])
        if not verb or split.start() < 40 or len(source) - split.end() < 25:
            continue
        tail = source[split.end():]
        tail = re.sub(r"\band ([a-z]+ing)\b", lambda m: "and " + RESULT_VERBS.get(m[1], m[1]), tail)
        candidate = source[:split.start()] + ". " + verb.capitalize() + " " + tail
        if not edit_reason(source, candidate):
            return candidate
    return source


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
