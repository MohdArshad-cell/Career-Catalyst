"""Link JD requirements to candidate evidence without inferring missing qualifications."""
import re

from .contracts import Match
from .requirements import ELIGIBILITY, NEGATED, SENIORITY, TERM_PATTERNS

PRACTICE = {"bullet", "practice", "custom"}
EVIDENCE = PRACTICE | {"skill", "summary", "credential"}
ACTION = re.compile(r"\b(?:build|develop|design|implement|optimi[sz]e|migrat\w+|deploy|manage|review|maintain|automate)\b", re.I)
NEGATIVE_EVIDENCE = re.compile(
    r"\b(?:not|never|without|no experience|plan(?:s|ned|ning)? to|want(?:s|ed)? to|"
    r"learning|interested in|familiar with|exposure to|coursework|tutorial|evaluated)\b", re.I
)
STRENGTH = {"explicit": 4, "equivalent": 3, "partial": 2, "uncertain": 1, "absent": 0}
PRIORITY = {"required": 3, "preferred": 2, "unclear": 1, "eligibility": 0}


def match_requirements(requirements, facts):
    return [match_requirement(requirement, facts) for requirement in requirements]


def match_requirement(requirement, facts):
    best = Match(requirement=requirement, status="absent")
    clause = requirement.context or requirement.excerpt
    if (requirement.priority == "eligibility" or ELIGIBILITY.search(clause)
            or SENIORITY.search(clause) or NEGATED.search(clause)):
        return best.model_copy(update={"status": "uncertain"})
    task = ACTION.search(clause)
    for fact in facts:
        if fact.kind not in EVIDENCE:
            continue
        source = fact.text_value or fact.text
        for term in requirement.alternatives:
            for index, (_, pattern) in enumerate(TERM_PATTERNS.get(term, [])):
                phrase = pattern.search(source)
                if not phrase:
                    continue
                status = "equivalent" if index else "explicit"
                if NEGATIVE_EVIDENCE.search(source):
                    status = "uncertain"
                elif task:
                    stem = task.group().lower()[:4]
                    if stem == "buil":
                        action_matches = re.search(r"\b(?:build\w*|built)\b", source, re.I)
                    else:
                        action_matches = re.search(r"\b" + re.escape(stem) + r"\w*\b", source, re.I)
                    if fact.kind not in PRACTICE or not action_matches:
                        status = "partial"
                if STRENGTH[status] > STRENGTH[best.status]:
                    best = Match(requirement=requirement, status=status,
                                 source_id=fact.id, phrase=phrase.group(), source_text=source)
    if best.status == "absent" and not any(term in TERM_PATTERNS for term in requirement.alternatives):
        best.status = "uncertain"
    return best


def rank(matches):
    return sum(PRIORITY[match.requirement.priority]
               for match in matches if match.status in {"explicit", "equivalent"})
