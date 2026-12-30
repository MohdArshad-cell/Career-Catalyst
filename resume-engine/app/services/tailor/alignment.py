"""Small local relevance signals for one structured generation and its value check."""
from collections import Counter
import re

from .validation import (FORMS, NEGATION, OWNERSHIP, TEAM, edit_reason, metrics, normalize_aliases,
                         professional_terms, terms, versions)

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


def project_score(entry, weights):
    """Reward demonstrated work after matching the target, not a long tool list."""
    bullets = entry.get("descriptionPoints") or []
    body = " ".join(bullets)
    demonstrated = relevance(body, weights)
    coverage = relevance(" ".join([entry.get("name") or "", entry.get("tech_stack") or "", body]), weights)
    if not demonstrated:
        return coverage
    # Cap both bonuses and count each matching term only once per project.
    measured = sum(bool(metrics(row)) for row in bullets if relevance(row, weights))
    return coverage + min(6, demonstrated) + 2 * min(2, measured)


def priorities(data, sources, evidence, protected, weights):
    """Pass only indices and supported terms. Missing requirements are never resume facts."""
    available = set(terms(evidence))
    normalized = normalize_aliases(evidence).casefold()
    available.update(f"{name} {version}" for name, version in versions(normalized))
    examples = related_examples(data["job"])
    available.update(example for example in examples if example in normalized)
    satisfied = set()
    for line in data["job"].splitlines():
        if re.search(r"\bor\b", line, re.I):
            options = {f"{name} {version}" for name, version in versions(normalize_aliases(line))}
            if options & available:
                satisfied.update(options)
    for category, members in EXAMPLES.items():
        if set(members) & examples & available:
            satisfied.update(terms(category))
            satisfied.update(terms(category + "s"))
    ranked = sorted(weights, key=weights.get, reverse=True)
    scores = []
    for i, source in enumerate(sources):
        score = relevance(source, weights)
        if score:
            proof = protected.get(i)
            quantified = bool(proof.amounts) if proof else bool(metrics(source))
            scores.append((i, score + 2 * quantified + 2 * bool(WEAK.search(source))))
    scores.sort(key=lambda pair: -pair[1])
    accounted = available | examples | satisfied
    return {"priority_ids": [i for i, _ in scores[:min(16, data["edit_limit"])]],
            "matched": [word for word in ranked if word in available][:10],
            "unsupported": [word for word in ranked if word not in accounted][:6]}


def improvement(source, text, weights):
    """Evaluate presentation only after evidence verification. Zero means cosmetic."""
    words = lambda row: re.findall(r"[\w+#]+", row.casefold())
    before, after = words(source), words(text)
    if not after or before == after or text.endswith(("...", "…")):
        return 0
    # Formatting a number, changing spacing or expanding an abbreviation
    # alone should never accumulate enough points to charge for a rewrite.
    if words(normalize_aliases(source)) == words(normalize_aliases(text)):
        return 0
    if WEAK.match(text) and not WEAK.match(source):
        return 0
    if WEAK.match(source) and not WEAK.match(text):
        return 2
    passive = re.compile(r"\b(?:was|were|been|being)\s+\w+ed\b", re.I)
    if passive.search(source) and not passive.search(text):
        return 2
    if ACTION_BREAK.search(text) and not ACTION_BREAK.search(source):
        return 1
    # A lone interchangeable verb or change of preposition is not a rewrite.
    content = lambda row: [w for w in row if w not in {"the", "an", "a", "with", "using", "via", "in", "by", "on"}]
    old, new = content(before), content(after)
    if old == new or old[1:] == new[1:]:
        return 0
    if relevance(text, weights) > relevance(source, weights):
        return 1
    if metrics(source) and old[0] != new[0] and re.search(r"\d", text):
        return 1
    if professional_terms(source) != professional_terms(text):
        return 1
    # A syntactic recast can clarify the same sequence of technical concepts.
    removed = Counter(old) - Counter(new)
    added = Counter(new) - Counter(old)
    if sum(removed.values()) >= 2 or sum(added.values()) >= 2:
        return 1
    return 0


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


def enough_value(eligible, gains, summary_gain, weights):
    """Price substantial work independently of the number of bullets selected."""
    if summary_gain >= 3:
        return True
    if not eligible:
        return False
    # Keep the existing free partial tier for a single change in a long resume.
    total = sum(gains) + summary_gain
    already_aligned = (len(eligible) >= 4 and
                       sum(not WEAK.match(row) and relevance(row, weights) > 0
                           for row in eligible) >= len(eligible) * .75)
    if already_aligned or len(eligible) >= 8 or sum(map(len, eligible)) >= 1000:
        return total >= 3 and len(gains) + bool(summary_gain) >= 2
    if len(eligible) >= 4:
        return total >= 2
    return total >= 2 or bool(summary_gain)
