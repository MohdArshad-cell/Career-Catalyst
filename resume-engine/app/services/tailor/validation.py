"""Check attributed edits independently. Keep source facts when an edit fails."""
from collections import Counter
import re

METRIC = re.compile(
    r"(?<!\w)(?P<sign>[+\-\u2212])?\s*(?P<currency>[$\u20b9\u20ac\u00a3]|USD\s+|EUR\s+|GBP\s+|INR\s+)?"
    r"\s*(?P<value>\d+(?:,\d{3})*(?:\.\d+)?)"
    r"(?:\s*(?P<scale>thousand|million|billion|[kmb](?!\w)))?"
    r"(?:\s*(?P<unit>percentage points?|percent\b|%|milliseconds?|ms\b|seconds?|minutes?|hours?|"
    r"days?|weeks?|months?|years?|users?|requests?|customers?|kg\b|km\b|[kmgt]b\b|rps\b|"
    r"secs?\b|mins?\b|hrs?\b|s\b|x\b|×))?(?P<plus>\+)?", re.I
)


DECREASE = re.compile(r"\b(?:reduc\w*|cut(?:ting|s)?|lower\w*|decreas\w*|drop\w*|declin\w*|"
                      r"shorten\w*|trim\w*|slashed|shrank|fell|fewer|less|down|sav(?:ed|ing[s]?))\b", re.I)
INCREASE = re.compile(r"\b(?:increas\w*|rais\w*|boost\w*|grew|grow\w*|lift\w*|gain\w*|"
                      r"expand\w*|rose|ris[ei]\w*|higher|more|up)\b", re.I)
OUTCOME = re.compile(
    r"\b(?:(?P<latency>latenc(?:y|ies)|response times?)|(?P<cost>costs?|expenses?|spending|expenditure)"
    r"|(?P<revenue>revenues?)|(?P<profit>profits?)|(?P<error>errors?|failures?|defects?)"
    r"|(?P<throughput>throughput)|(?P<availability>uptime|availability)|(?P<downtime>downtime)"
    r"|(?P<retention>retention)|(?P<churn>churn)|(?P<conversion>conversions?)"
    r"|(?P<accuracy>accuracy)|(?P<time>time|duration)|(?P<memory>memory)|(?P<cpu>cpu)"
    r"|(?P<sales>sales)|(?P<satisfaction>satisfaction)|(?P<engagement>engagement)"
    r"|(?P<efficiency>efficiency)|(?P<productivity>productivity)|(?P<traffic>traffic))\b", re.I)
CLAUSE = re.compile(r"[;\n]|[,.](?!\d)|\b(?:and|while|but)\b", re.I)
UNIT_ALIASES = {"percent": "%", "millisecond": "ms", "milliseconds": "ms",
                "second": "s", "seconds": "s", "sec": "s", "secs": "s",
                "minute": "min", "minutes": "min", "mins": "min",
                "hour": "hr", "hours": "hr", "hrs": "hr", "×": "x"}


def metrics(text):
    """Bind each amount to its outcome and direction within the same clause."""
    result = []
    for clause in CLAUSE.split(text):
        amounts = list(METRIC.finditer(clause))
        if not amounts:
            continue
        outcomes = list(OUTCOME.finditer(clause))
        directions = [(m, sign) for pattern, sign in ((DECREASE, -1), (INCREASE, 1))
                      for m in pattern.finditer(clause)]
        for item in amounts:
            def distance(match):
                return max(item.start() - match.end(), match.start() - item.end(), 0)

            outcome = min(outcomes, key=distance).lastgroup if outcomes else None
            direction = min(directions, key=lambda pair: distance(pair[0]))[1] if directions else 0
            unit = (item["unit"] or "").casefold()
            # A baseline, endpoint and relative change are different claims.
            bound = re.search(r"\b(from|to)\s*$", clause[max(0, item.start()-10):item.start()], re.I)
            result.append(((item["sign"] or "").replace("\u2212", "-"),
                           (item["currency"] or "").strip().casefold(),
                           item["value"].replace(",", ""), (item["scale"] or "").casefold(),
                           UNIT_ALIASES.get(unit, unit), item["plus"], outcome, direction,
                           bound[1].casefold() if bound else None))
    return tuple(result)



UNSAFE = re.compile(r"[\x00-\x1f\ud800-\udfff\\{}<>]|\*\*|\[private\]|https?://|@", re.I)
OWNERSHIP = re.compile(r"\b(lead|led|managed|owned|directed|spearheaded|supervised|headed|oversaw|independently|solely)\b", re.I)
TEAM = re.compile(r"\b(assisted|supported|helped|contributed|collaborat\w+|partnered|team|jointly|co-developed)\b", re.I)
CREDENTIAL = re.compile(r"\b(certified|licensed|phd|master['\u2019]?s|bachelor['\u2019]?s|principal|senior|director|chief|executive|expert|enterprise|production|patent\w*)\b", re.I)
SPECIALIZED = re.compile(r"(?<![\w+#])(?:[A-Z]{2,}[a-z]*|[A-Za-z]+[A-Z]\w*|[A-Za-z]+\.[A-Za-z]+|[A-Za-z]+[+#]+|[A-Za-z]+\d+)(?![\w+#])")
# Additional high-risk terms supplement detection of names from any domain.
TOOLS = re.compile(r"\b(?:python|java|golang|rust|react|kubernetes|docker|terraform|angular|kotlin|swift|"
                   r"tableau|excel|salesforce|sap|oracle|postgresql|mysql|spring boot|redis|figma|linux|azure|"
                   r"spark|django|flask|jenkins|kafka|git|pandas|pytorch|snowflake|databricks|revit|autocad|"
                   r"micrometer|groq|gemini|aws|gcp|mongodb|sqlite|nodejs|typescript|javascript|"
                   r"fastapi|supabase|graphql|elasticsearch|flutter|php|scala|ruby|sql|html|css)\b", re.I)

# A related technology alone cannot substantiate a new responsibility or outcome.
CLAIMS = tuple(re.compile(r"\b(?:" + pattern + r")\b", re.I) for pattern in (
    r"mentor\w*|coach\w*|train(?:ed|ing)",
    r"hir(?:e|ed|ing)|recruit\w*",
    r"deploy\w*|releas\w*|launch\w*|ship(?:ped|ping)|roll(?:ed)? out",
    r"architect\w*|design\w*",
    r"migrat\w*|transitioned",
    r"automat\w*",
    r"award\w*|won|winner",
    r"at scale",
    r"promot(?:ed|ion)",
    r"employed|worked at|joined",
))


def supported_skill(term, evidence):
    if not 0 < len(term) <= 80 or UNSAFE.search(term):
        return False
    for match in re.finditer(r"(?<![\w+#])" + re.escape(term) + r"(?![\w+#])", evidence, re.I):
        prefix = evidence[max(0, match.start()-45):match.start()]
        if not re.search(r"\b(?:no|without|never|lack(?:ing)?|not)\s+(?:\w+\s+){0,4}$", prefix, re.I):
            return True
    return False


def grounded(source, text):
    if not text.strip() or UNSAFE.search(text):
        return False
    if any(not supported_skill(term, source) for term in OWNERSHIP.findall(text)):
        return False
    if any(pattern.search(text) and not pattern.search(source) for pattern in CLAIMS):
        return False
    if TEAM.search(text) and not TEAM.search(source):
        return False
    if (DECREASE.search(text) and not DECREASE.search(source)) or (
            INCREASE.search(text) and not INCREASE.search(source)):
        return False
    names = set(SPECIALIZED.findall(text) + TOOLS.findall(text) + CREDENTIAL.findall(text))
    names.update(re.findall(r"(?<![.!?])\s([A-Z][a-z]{2,})\b", text))
    return all(supported_skill(name, source) or supported_skill(name + "s", source) or
               (name.endswith("s") and supported_skill(name[:-1], source)) for name in names)


def safe_edit(source, text):
    if not grounded(source, text) or Counter(metrics(text)) != Counter(metrics(source)):
        return False
    if TEAM.search(source) and not TEAM.search(text):
        return False
    if OWNERSHIP.search(source) and not OWNERSHIP.search(text):
        return False
    # Preserve explicit employer/project names even when the rewrite omits them.
    for name in re.findall(r"\b(?:[Aa]t|[Ff]or|[Pp]roject|[Cc]lient)\s+([A-Z]\w*(?:\s+[A-Z]\w*)*)", source):
        if not supported_skill(name, text):
            return False
    if not related(source, text):
        return False
    if re.search(r"\b(?:without|never|not|no)\b", source, re.I) and not re.search(
            r"\b(?:without|never|not|no)\b", text, re.I):
        return False
    if len(text) < len(source) * .45 or len(text) > max(120, len(source) * 2):
        return False
    # Keep named technologies, initialisms and percentile identifiers in their
    # original bullet. A project-level stack is not a substitute for this evidence.
    for term in TOOLS.findall(source) + SPECIALIZED.findall(source):
        if not supported_skill(term, text) and not supported_skill(term + "s", text) and not (
                term.endswith("s") and supported_skill(term[:-1], text)):
            return False
    if any(token not in text for token in re.findall(r"(?<!\w)@\w+", source)):
        return False
    return True


def related(source, text):
    """Require a shared subject, without imposing the original sentence structure."""
    def words(value):
        return {word.casefold().rstrip("s") for word in re.findall(r"[\w+#]{3,}", value)
                if word.casefold() not in {"and","the","with","for","from","that","using","through","into"}}
    topics = words(source)
    return not topics or bool(topics.intersection(words(text)))


def safe_to_replace_summary(original, replacement, sources):
    """A metric that appears only in the summary must survive the rewrite."""
    retained = Counter(metrics(replacement))
    for source in sources:
        retained.update(metrics(source))
    return not (Counter(metrics(original)) - retained)


def safe_summary(evidence, text):
    return (len(text.split()) <= 90 and grounded(evidence, text) and related(evidence, text)
            and not (Counter(metrics(text)) - Counter(metrics(evidence))))
