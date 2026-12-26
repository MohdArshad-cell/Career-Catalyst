"""Link JD requirements to candidate evidence without inferring missing qualifications."""
import re
from rapidfuzz.fuzz import token_set_ratio

from .contracts import Match
from .requirements import ELIGIBILITY, NEGATED, SENIORITY, TERM_PATTERNS, term_pattern

PRACTICE = {"bullet", "practice", "custom"}
EVIDENCE = PRACTICE | {"skill", "summary", "credential"}
ACTION = re.compile(r"\b(?:build|develop|design|implement|optimi[sz]e|migrat\w+|deploy|manage|review|maintain|automate)\b", re.I)
SCOPE_BREAK = re.compile(r"[;!?]|\.\s+|\b(?:but|however|while|and\s+(?:built|used|developed))\b", re.I)
EVIDENCE_CUE = re.compile(
    r"(?P<negative>\b(?:no (?:prior )?experience with|never used|did not use|not proficient in|not experienced with|without)\b)"
    r"|(?P<partial>\b(?:currently learning|learning to use|(?<!machine )(?<!deep )(?<!reinforcement )learning(?=\s+\S)|familiar with|exposure to|training in|interested in)\b)"
    r"|(?P<uncertain>\b(?:evaluated|considered|trialed)\b)"
    r"|(?P<explicit>\b(?:built|developed|implemented|deployed|operated|maintained|used)\b)", re.I
)


def phrase_context(source, position):
    boundary = list(SCOPE_BREAK.finditer(source, 0, position))
    start = boundary[-1].start() if boundary else 0
    cues = list(EVIDENCE_CUE.finditer(source, start, position))
    return cues[-1].lastgroup if cues else None


STRENGTH = {"explicit": 4, "equivalent": 3, "partial": 2, "uncertain": 1, "absent": 0}
PRIORITY = {"required": 3, "preferred": 2, "unclear": 1, "eligibility": 0}


TASK_WORDS = re.compile(r"[a-z][a-z0-9-]{2,}", re.I)
STOP_WORDS = {"and", "the", "with", "for", "using", "will", "should", "required", "preferred", "must", "have",
              "years", "experience", "candidate", "our", "your", "this", "team"}


def contextual_candidate(clause, source):
    """Retrieve related evidence for review without asserting an equivalent claim."""
    query = set(TASK_WORDS.findall(clause.casefold())) - STOP_WORDS
    evidence = set(TASK_WORDS.findall(source.casefold())) - STOP_WORDS
    if len(query) < 4 or len(query & evidence) < 3:
        return False
    return token_set_ratio(" ".join(sorted(query)), " ".join(sorted(evidence))) >= 82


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
        if fact.kind not in EVIDENCE or (requirement.category in {"education", "certification"} and fact.kind != "credential"):
            continue
        source = fact.text_value or fact.text
        for term in requirement.alternatives:
            for index, (_, pattern) in enumerate(TERM_PATTERNS.get(term) or [(term, term_pattern(term))]):
                for phrase in pattern.finditer(source):
                    context = phrase_context(source, phrase.start())
                    status = "equivalent" if index else "explicit"
                    if context == "negative":
                        continue
                    if context in {"partial", "uncertain"}:
                        status = context
                    elif task:
                        stem = task.group().lower()[:4]
                        action_found = re.search(r"\b(?:build\w*|built)\b" if stem == "buil" else
                                                 r"\b" + re.escape(stem) + r"\w*\b", source, re.I)
                        if fact.kind not in PRACTICE or not action_found:
                            status = "partial"
                    if STRENGTH[status] > STRENGTH[best.status]:
                        best = Match(requirement=requirement, status=status,
                                     source_id=fact.id, phrase=phrase.group(), source_text=source)
    if best.status == "absent" and task and not any(term in TERM_PATTERNS for term in requirement.alternatives):
        for fact in facts:
            source = fact.text_value or fact.text
            if fact.kind in PRACTICE and not EVIDENCE_CUE.search(source) and contextual_candidate(clause, source):
                return Match(requirement=requirement, status="partial", source_id=fact.id, source_text=source)
    return best


def rank(matches):
    return sum(PRIORITY[match.requirement.priority]
               for match in matches if match.status in {"explicit", "equivalent"})
