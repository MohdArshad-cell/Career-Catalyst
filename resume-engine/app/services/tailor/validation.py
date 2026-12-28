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
TEAM = re.compile(r"\b(participat\w+|assisted|supported|helped|contributed|collaborat\w+|partnered|team|jointly|co-developed)\b", re.I)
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



# Normalize proven equivalents, never infer related tools or versions.
ALIASES = {
    "restful": "rest", "apis": "api", "postgres": "postgresql", "k8s": "kubernetes",
    "node.js": "nodejs", "js": "javascript", "amazon web services": "aws",
    "continuous integration": "ci", "response times": "latency", "response time": "latency",
    "springboot": "spring boot", "llms": "llm", "percent": "%", "milliseconds": "ms",
    "millisecond": "ms", "seconds": "s", "minutes": "min", "hours": "hr",
}
ALIAS = re.compile(r"(?<![\w+#])(?:" + "|".join(map(re.escape, ALIASES)) + r")(?![\w+#])", re.I)
TOKEN = re.compile(r"\.?\w+(?:[.]\w+)*(?:\+\+|#)?")
GRAMMAR = set("a an the and or of for in at on via with by using used use through into to from as "
              "is was are were has have had that which this while including across within my i "
              "responsible worked working successfully effectively duties included tasked utilizing utilized".split())
# Small equivalence classes for writing, independent of industry vocabulary.
FORMS = {term: group[0] for group in (
    ("built", "build", "building", "developed", "developing", "development", "implemented",
     "implementing", "implementation", "created", "creating"),
    ("reduced", "decreased", "lowered", "cut", "cutting", "reducing", "decreasing", "reduction"),
    ("increased", "raised", "increasing", "increase", "boosted"),
    ("analyzed", "analysed", "analyzing", "analysing", "analysis"),
    ("maintained", "maintaining", "maintenance"), ("prepared", "preparing", "preparation"),
    ("designed", "designing", "design"), ("integrated", "integrating", "integration"),
    ("automated", "automating", "automation"), ("reviewed", "reviewing", "review"),
    ("coordinated", "coordinating", "coordination"), ("tested", "testing"),
    ("supported", "assisted", "helped"), ("collaborated", "partnered"),
    ("contributed", "participated"), ("wrote", "writing", "authored"),
    ("optimized", "optimised", "optimizing", "optimization"),
    ("managed", "managing"), ("delivered", "delivering"), ("monitored", "monitoring"),
    ("documented", "documenting"), ("performed", "conducted"),
    ("engineered", "engineering"), ("configured", "configuring"),
    ("established", "establishing"), ("eliminated", "eliminating"),
    ("lifted", "lifting"), ("improved", "improving"), ("ensured", "ensuring"),
    ("prevented", "preventing"), ("mitigated", "mitigating"), ("served", "serving"),
    ("sustained", "sustaining"), ("enabled", "enabling"), ("streamlined", "streamlining"),
    ("orchestrated", "orchestrating"), ("processed", "processing"),
) for term in group}
NEGATION = re.compile(r"\b(?:no|not|never|without|lack\w*|unable|except|excluding)\b", re.I)


def normalize_aliases(text):
    return ALIAS.sub(lambda m: ALIASES[m[0].casefold()], text)


def terms(text):
    """Keep even unfamiliar lowercase nouns, compounds, version numbers and C++/C#."""
    return [FORMS.get(word, word) for word in TOKEN.findall(normalize_aliases(text).casefold())
            if word not in GRAMMAR]


def metric_reason(source, text, summary=False):
    original, proposed = Counter(metrics(source)), Counter(metrics(text))
    if proposed - original:
        return "changed_numbers"
    if not summary and original - proposed:
        return "missing_metrics"
    return None


def claim_reason(source, text, *, bullet=False):
    checked = text
    if bullet:
        # Only permit literal source annotations and numeric bounds. Dropping a
        # comparison sign is also a change to the claim, even if the number matches.
        literal = re.compile(r"(?<![\w.])@[A-Za-z_]\w*|[<>]=?\s*\d+(?:[.,]\d+)*[%\w]*")
        if literal.findall(source) != literal.findall(text):
            return "changed_numbers" if re.search(r"[<>]", source) else "unsafe_format"
        checked = literal.sub("", text)
    if not text.strip() or UNSAFE.search(checked):
        return "unsafe_format"
    if any(not supported_skill(term, source) for term in OWNERSHIP.findall(text)):
        return "ownership"
    if TEAM.search(text) and not TEAM.search(source):
        return "ownership"
    if any(pattern.search(text) and not pattern.search(source) for pattern in CLAIMS):
        return "responsibility"
    if (DECREASE.search(text) and not DECREASE.search(source)) or (
            INCREASE.search(text) and not INCREASE.search(source)):
        return "semantic_mismatch"
    names = set(SPECIALIZED.findall(text) + TOOLS.findall(text) + CREDENTIAL.findall(text))
    if any(not supported_skill(name, source) for name in names):
        return "unsupported_technology" if not CREDENTIAL.search(text) else "qualification"
    return None


def edit_reason(source, text):
    """Return only a fixed diagnostic code. Evidence is always the attributed bullet."""
    source, text = normalize_aliases(source), normalize_aliases(text)
    reason = metric_reason(source, text) or claim_reason(source, text, bullet=True)
    if reason:
        return reason
    if bool(TEAM.search(source)) != bool(TEAM.search(text)) or (
            set(map(str.lower, OWNERSHIP.findall(source))) != set(map(str.lower, OWNERSHIP.findall(text)))):
        return "ownership"
    if NEGATION.search(source) or NEGATION.search(text):
        # Dropping or moving a qualifier can reverse an otherwise identical claim.
        if terms(source) != terms(text):
            return "semantic_mismatch"
    if bool(re.search(r"\bor\b", source, re.I)) != bool(re.search(r"\bor\b", text, re.I)):
        return "semantic_mismatch"
    # Version numbers cannot move from one tool to another within a bullet.
    def versions(value):
        return {(m[0].casefold(), version[1]) for m in TOOLS.finditer(value)
                if (version := re.match(r"\s+v?(\d+(?:\.\d+)*)\b", value[m.end():], re.I))}

    if versions(source) != versions(text):
        return "changed_numbers"
    if len(text) < len(source) * .45 or len(text) > max(120, len(source) * 2):
        return "length_guard"
    for name in re.findall(r"\b(?:[Aa]t|[Ff]or|[Pp]roject|[Cc]lient)\s+([A-Z]\w*(?:\s+[A-Z]\w*)*)", source):
        if not supported_skill(name, text):
            return "attribution"
    if any(not supported_skill(name, text) for name in TOOLS.findall(source) + SPECIALIZED.findall(source)):
        return "missing_technology"
    before, after = terms(source), terms(text)
    if not before or not after:
        return "semantic_mismatch"
    novel = set(after) - set(before)
    if novel:
        if after[0] in novel and re.search(r"(?:ed|ing)$", after[0]):
            return "responsibility"
        # Distinguish possible unrecognized inflections for review, never approve
        # a fuzzy match. E.g. finance and financing may mean different things.
        prefixes = {word[:5] for word in before}
        if all(len(word) >= 5 and word[:5] in prefixes for word in novel):
            return "unrecognized_paraphrase"
        return "unsupported_capability"
    if Counter(before) != Counter(after):
        return "missing_evidence"
    # A bag of matching numbers cannot prove which achievement belongs to which metric.
    if len(metrics(source)) > 1 and metrics(source) != metrics(text):
        return "semantic_mismatch"
    return None


def safe_edit(source, text):
    return edit_reason(source, text) is None


def safe_to_replace_summary(original, replacement, sources):
    """A metric that appears only in the summary must survive the rewrite."""
    retained = Counter(metrics(replacement))
    for source in sources:
        retained.update(metrics(source))
    return not (Counter(metrics(original)) - retained)


SUMMARY_WORDS = set("experience experienced background focus focused specializes specializing skills skilled "
                    "knowledge strengths hands practical professional include includes".split())


def safe_summary(evidence, text):
    """Check each sentence against resume facts only, never the job or priority hints."""
    if not text.strip() or len(text.split()) > 90 or UNSAFE.search(text):
        return False
    evidence, text = normalize_aliases(evidence), normalize_aliases(text)
    rows = [row for row in evidence.splitlines() if row.strip() and not NEGATION.search(row)]
    available = set(terms(" ".join(rows)))
    if metric_reason(evidence, text, summary=True) or claim_reason(evidence, text):
        return False
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        facts = set(terms(sentence)) - SUMMARY_WORDS
        if not facts or not facts <= available:
            return False
        # Lists of strengths can draw on multiple rows. Actions, ownership and
        # numbers must be attributable to a single source, including team scope.
        if (metrics(sentence) or OWNERSHIP.search(sentence) or TEAM.search(sentence)
                or any(pattern.search(sentence) for pattern in CLAIMS)
                or any(w.endswith("ed") for w in facts)
                or facts.intersection(FORMS.values())):
            if not any(facts <= set(terms(row)) and not metric_reason(row, sentence, summary=True)
                       and not claim_reason(row, sentence)
                       and (not TEAM.search(row) or TEAM.search(sentence)) for row in rows):
                return False
    return True
