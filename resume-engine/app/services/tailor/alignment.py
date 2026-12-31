"""Small local relevance signals for one structured generation."""
from collections import Counter
import re

from .validation import (FORMS, NEGATION, OWNERSHIP, TEAM, edit_reason, metrics, normalize_aliases,
                         terms, versions)

WEAK = re.compile(r"^(?:[-*•▪]\s*)?(?:i\s+)?(?:was\s+)?(?:responsible for|worked on|tasked with|"
                  r"in charge of|duties included|involved in)\b", re.I)
JOBS = re.compile(r"\b(?:must|required|mandatory|essential|minimum|responsibilities|you will)\b", re.I)
PREFERRED = re.compile(r"\b(?:preferred|optional|bonus|nice to have|plus)\b", re.I)
STOP = set("job candidate role work team working years year experience ability strong knowledge skills "
           "required requirements responsibilities must preferred degree looking will you our".split())

# Directional relevance only: an explicit example can match a broad requirement.
# Neither these associations nor the JD ever enter the factual validator.
EXAMPLES = {
    "relational database": ("mysql", "postgresql", "sqlite", "mariadb", "sql server"),
    "data visualization": ("tableau", "power bi", "matplotlib"),
    "machine learning": ("scikit-learn", "pytorch", "tensorflow"),
    "data pipelines": ("airflow", "dbt", "spark"),
    "computer aided design": ("solidworks", "autocad", "catia"),
    "circuit simulation": ("spice", "ltspice", "pspice"),
    "patient monitoring": ("vital signs", "vitals", "telemetry"),
    "financial reporting": ("balance sheets", "income statements", "cash flow"),
    "digital marketing": ("seo", "email campaigns", "paid search"),
    "project scheduling": ("primavera", "ms project", "critical path"),
    "requirements analysis": ("user stories", "acceptance criteria", "requirements gathering"),
    "people management": ("supervised", "coached", "mentored"),
}


def related_examples(job):
    normalized = job.casefold().replace("-", " ")
    return {example for category, examples in EXAMPLES.items() if category in normalized
            for example in examples}


DUTIES = re.compile(r"\b(?:responsibilities|duties|what you.ll do|you will|day.to.day)\b", re.I)
TITLE = re.compile(r"^(?:(?:job title|position|role)\s*[:-]\s*)?([^:!?]{3,80})$", re.I)


def job_brief(job):
    """Partition the JD once, keeping alternatives and contextual language intact."""
    sections = {}
    section = "context"
    for line in job.splitlines():
        if not sections and (match := TITLE.fullmatch(line)) and not (
                JOBS.search(line) or PREFERRED.search(line) or DUTIES.search(line)
                or re.search(r",|\bor\b|[.?!]$", line, re.I)):
            sections["role"] = match[1]
            continue
        if PREFERRED.search(line):
            section = "preferred"
        elif DUTIES.search(line):
            section = "duties"
        elif JOBS.search(line) or re.search(r"\b(?:qualifications|requirements)\b", line, re.I):
            section = "required"
        elif line.endswith(":"):
            section = "context"
        sections.setdefault(section, []).append(line)
    return sections


def job_weights(job, brief=None):
    """Prioritize recurring requirements. Keep employer wishes out of the evidence."""
    weights = Counter()
    weight = 2
    role = (brief or job_brief(job)).get("role")
    for line in job.splitlines():
        if not line.strip():
            continue
        if PREFERRED.search(line):
            weight = 1
        elif JOBS.search(line) or DUTIES.search(line):
            weight = 3
        elif line.endswith(":"):
            weight = 2
        for word in terms(line):
            # Match JD imperatives to demonstrated actions for ranking only.
            word = FORMS.get(word + "ed", FORMS.get(word + "d", word))
            if word not in STOP and not word.isdigit():
                # A recurring preference cannot outweigh a title or a requirement.
                strength = 8 if role and line.endswith(role) else weight
                weights[word] = max(weights[word], strength)
        for tool, version in versions(normalize_aliases(line)):
            weights[f"{tool} {version}"] = max(weights[f"{tool} {version}"], weight + 2)
    for example in sorted(related_examples(job)):
        weights.setdefault(example, 2)
    return {word: min(value, 8) for word, value in weights.items()}


def relevance(text, weights):
    tokens = set(terms(text))
    normalized = normalize_aliases(text).casefold()
    for tool, version in versions(normalized):
        versioned = f"{tool} {version}"
        if versioned in weights:
            tokens.add(versioned)
        elif any(k.startswith(tool + " ") and k[-1].isdigit() for k in weights):
            tokens.discard(tool)
    tokens.update(k for k in weights if (" " in k or "-" in k) and not k[-1].isdigit()
                  and k in normalized)
    return sum(weights.get(term, 0) for term in tokens)


def priorities(data, sources, evidence, weights):
    """Pass only indices and supported terms. Missing requirements are never resume facts."""
    available = set(terms(evidence))
    normalized = normalize_aliases(evidence).casefold()
    available.update(f"{name} {version}" for name, version in versions(normalized))
    examples = related_examples(data["job"])
    available.update(example for example in examples if example in normalized)
    ranked = sorted(weights, key=weights.get, reverse=True)
    scores = []
    for i, source in enumerate(sources):
        score = relevance(source, weights)
        if score:
            quantified = bool(metrics(source))
            scores.append((i, score + 2 * quantified + 2 * bool(WEAK.search(source))))
    scores.sort(key=lambda pair: -pair[1])
    return {"priority_ids": [i for i, _ in scores[:min(16, data["edit_limit"])]],
            "matched": [word for word in ranked if word in available][:10]}


ACTION_BREAK = re.compile(r"[.!?]\s+(?:[A-Z]\w+ed|Built|Cut|Led|Wrote|Won)\s")
DIRECT = {
    "developing": "Developed", "building": "Built", "testing": "Tested",
    "preparing": "Prepared", "analyzing": "Analyzed", "designing": "Designed",
    "reviewing": "Reviewed", "coordinating": "Coordinated", "maintaining": "Maintained",
    "documenting": "Documented", "monitoring": "Monitored", "integrating": "Integrated",
    "implementing": "Implemented", "inspecting": "Inspected", "managing": "Managed",
    "reconciling": "Reconciled", "tracking": "Tracked", "validating": "Validated",
}
RESULT_VERBS = {
    "reducing": "reduced", "cutting": "cut", "improving": "improved", "increasing": "increased",
    "automating": "automated", "optimizing": "optimized", "eliminating": "eliminated",
    "monitoring": "monitored", "integrating": "integrated", "mitigating": "mitigated",
    "ensuring": "ensured", "lifting": "lifted", "serving": "served", "enabling": "enabled",
    "streamlining": "streamlined", "processing": "processed", "preventing": "prevented",
}


def clarify_result(source):
    """Source-only fallback for long action/result sentences. Never used for billing."""
    start = re.match(r"(?i)^(?:I was |was )?(?:responsible for|duties included) (\w+ing) ", source)
    if start and start[1].casefold() in DIRECT and not NEGATION.search(source):
        tail = source[start.end():]
        if not re.search(r"\b(?:and|or)\s+(?!spring\b)\w+ing\b", tail, re.I):
            candidate = DIRECT[start[1].casefold()] + " " + tail
            if not edit_reason(source, candidate):
                return candidate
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
