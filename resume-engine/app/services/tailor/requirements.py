"""Conservative English JD extraction with reviewed aliases and source excerpts."""
import json
import re
from functools import lru_cache
from pathlib import Path

from .contracts import Requirement

DICTIONARY_VERSION = "2"
DOMAINS = json.loads(
    Path(__file__).with_name(f"industry_terms_v{DICTIONARY_VERSION}.json").read_text(encoding="utf-8")
)
TERMS = {term: aliases for group in DOMAINS.values() for term, aliases in group.items()}


@lru_cache(maxsize=1024)
def term_pattern(term):
    # A period ends a sentence unless followed by text in the same token.
    return re.compile(r"(?<![\w+#])(?<!\w\.)" + re.escape(term)
                      + r"(?![\w+#]|\.[\w])", 0 if term in {"C", "R"} else re.I)


TERM_PATTERNS = {term: [(name, term_pattern(name)) for name in (term, *aliases)]
                 for term, aliases in TERMS.items()}
REQUIRED = re.compile(r"\b(required|must(?: have)?|essential|minimum|mandatory|need(?:ed)?)\b", re.I)
PREFERRED = re.compile(r"\b(preferred|desirable|nice to have|a plus|bonus|ideal(?:ly)?)\b", re.I)
NEGATED = re.compile(r"\b(no\s+(?:prior\s+)?|without\s+|not\s+required|not\s+necessary|not\s+needed|not\s+preferred)", re.I)
ELIGIBILITY = re.compile(r"\b(work auth[oa]rization|sponsorship|clearance|licen[cs](?:e|ed|ure)|citizenship|on[- ]site|relocat\w*)\b", re.I)
SENIORITY = re.compile(r"\b\d+\+?\s+years?\b", re.I)
SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9•*-])|[;\r\n]+")
HEADINGS = {
    "requirements": "required", "required": "required", "preferred": "preferred", "required qualifications": "required",
    "minimum qualifications": "required", "must have": "required",
    "preferred qualifications": "preferred", "nice to have": "preferred",
    "responsibilities": "unclear", "about the role": "unclear",
}


LIST_PREFIX = re.compile(
    r"^\s*[-*\u2022]?\s*(?:required(?: qualifications| skills)?|preferred(?: qualifications| skills)?|"
    r"skills|experience with|proficiency in|must have)\s*:\s*", re.I
)
LIST_DELIMITER = re.compile(r"\s*,\s*(?:and\s+)?|\s+and\s+", re.I)
QUALIFIER = re.compile(r"\s+(?:is |are )?(?:required|preferred|a plus|essential|mandatory)\b.*$", re.I)
TECHNICAL_TOKEN = re.compile(r"(?<![\w+#])(?:[A-Z][A-Z0-9]{1,12}|[A-Z][a-z]+[A-Z]\w*|\w+\.[a-zA-Z]{2,})(?![\w+#])")


def _terms(text, priority):
    prefix = LIST_PREFIX.match(text)
    offset = prefix.end() if prefix else 0
    body = text[offset:]
    candidates = []
    for term, aliases in TERM_PATTERNS.items():
        for _, pattern in aliases:
            candidates.extend((hit.start(), hit.end(), term) for hit in pattern.finditer(text))
    separators = list(LIST_DELIMITER.finditer(body))
    if prefix or (priority in {"required", "preferred"} and separators):
        start = 0
        for separator in [*separators, None]:
            stop = separator.start() if separator else len(body)
            value = QUALIFIER.sub("", body[start:stop]).strip(" .:-")
            left, right = offset + start, offset + stop
            if (value and len(value.split()) <= 5 and not re.search(r"\bor\b", value, re.I)
                    and not any(begin < right and end > left for begin, end, _ in candidates)):
                candidates.append((left, right, value))
            if separator:
                start = separator.end()
    for hit in TECHNICAL_TOKEN.finditer(body):
        left, right = offset + hit.start(), offset + hit.end()
        if not any(begin < right and end > left for begin, end, _ in candidates):
            candidates.append((left, right, hit.group()))
    selected = []
    for candidate in sorted(candidates, key=lambda item: (item[0], item[0] - item[1])):
        if not selected or selected[-1][1] <= candidate[0]:
            selected.append(candidate)
    return selected


def extract_requirements(jd):
    requirements = {}
    section = "unclear"
    for sentence in SPLIT.split(jd):
        excerpt = sentence.strip()
        if not excerpt or excerpt.casefold().startswith(("job title:", "position:", "role:")):
            continue
        if excerpt.rstrip(":").casefold() in HEADINGS:
            section = HEADINGS[excerpt.rstrip(":").casefold()]
            continue
        # Qualifiers may differ on either side of a comma within a sentence.
        for clause in re.split(r",\s*(?=[^,]+?\b(?:preferred|required|a plus)\b)", excerpt):
            if NEGATED.search(clause):
                continue
            preferred, required = PREFERRED.search(clause), REQUIRED.search(clause)
            priority = "preferred" if preferred else "required" if required else section
            hits = _terms(clause, priority)
            if ELIGIBILITY.search(clause):
                groups = [[clause]]
                priority = "eligibility"
            elif SENIORITY.search(clause):
                groups = [[clause]]
            else:
                groups = []
                end = 0
                for start, stop, term in hits:
                    if groups and re.fullmatch(r"\s*(?:or|/)\s*", clause[end:start], re.I):
                        groups[-1].append(term)
                    else:
                        groups.append([term])
                    end = stop
                if not groups and (priority != "unclear" or re.match(r"(?i)^(build|design|lead|manage|conduct|develop|deliver|maintain|coordinate|support)", clause)):
                    groups = [[QUALIFIER.sub("", clause).strip(" .:-") or clause]]
            for group in groups:
                options = list(dict.fromkeys(group))
                key = (priority == "eligibility", tuple(sorted(option.casefold() for option in options)))
                old = requirements.get(key)
                if old is None or (priority == "required" and old.priority != priority):
                    requirements[key] = Requirement(
                        id=old.id if old else f"req.{len(requirements)}",
                        term=" or ".join(options), alternatives=options, excerpt=excerpt,
                        priority=priority, context=clause,
                    )
    return list(requirements.values())



def describe(jd, requirements):
    title = re.search(r"^(?:job title|position|role):[ \t]*([^\r\n]{1,150})", jd, re.I | re.M)
    mentioned = {term for requirement in requirements for term in requirement.alternatives}
    domains = [name for name, vocabulary in DOMAINS.items() if mentioned.intersection(vocabulary)]
    return title.group(1).strip() if title else None, domains or ["general"]
