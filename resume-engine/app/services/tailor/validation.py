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
     "implement", "implementing", "implementation", "created", "creating", "engineered"),
    ("reduced", "decreased", "lowered", "cut", "cutting", "reducing", "decreasing", "reduction"),
    ("increased", "raised", "increasing", "increase", "boosted"),
    ("analyzed", "analysed", "analyzing", "analysing", "analysis"),
    ("maintained", "maintaining", "maintenance"), ("prepared", "preparing", "preparation"),
    ("designed", "designing", "design"), ("integrated", "integrating", "integration", "integrate"),
    ("automated", "automating", "automation"), ("reviewed", "reviewing", "review", "reviews"),
    ("coordinated", "coordinating", "coordination"), ("tested", "testing"),
    ("supported", "assisted", "helped"), ("collaborated", "partnered"),
    ("contributed", "participated"), ("wrote", "writing", "authored"),
    ("optimized", "optimised", "optimizing", "optimization"),
    ("managed", "managing"), ("delivered", "delivering"), ("monitored", "monitoring"),
    ("documented", "documenting"), ("performed", "conducted"),
    ("configured", "configuring"),
    ("established", "establishing"), ("eliminated", "eliminating"),
    ("lifted", "lifting"), ("improved", "improving"), ("ensured", "ensuring"),
    ("prevented", "preventing"), ("mitigated", "mitigating"), ("served", "serving"),
    ("sustained", "sustaining"), ("enabled", "enabling"), ("streamlined", "streamlining"),
    ("service", "services"), ("pump", "pumps"), ("inspected", "inspecting", "inspection", "inspections"),
    ("migrated", "migrating", "migration"),
    ("validated", "validating", "validation"), ("reconciled", "reconciling", "reconciliation"),
    ("evaluated", "evaluating", "evaluation"), ("facilitated", "facilitating"),
    ("tracked", "tracking"), ("forecast", "forecasting", "forecasted"),
    ("gathered", "gathering", "collected", "collecting"), ("planned", "planning"),
    ("organized", "organizing", "organised"),
    ("led", "leading"), ("resolved", "resolving"), ("diagnosed", "diagnosing"),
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


# Analyze independent predicates rather than pooling facts across a whole bullet.
# Only presentation phrases and established equivalents are interchangeable.
STYLE = re.compile(
    r"\b(?:in order to|for the purpose of|in the process of|as part of my duties|"
    r"was responsible for|responsibilities included|tasked with|duties included|"
    r"by means of|made use of|through the use of)\b", re.I)
PREDICATE = re.compile(
    r"(?:\s*(?:[,;]|\.(?=\s))\s*(?:and\s+)?|\s+(?:and|while|then|by)\s+)"
    r"(?=(?:built|cut|wrote|led|ran|oversaw|won|grew|taught|sent|drove|"
    r"(?!spring\b)\w{3,}(?:ed|ing))\b)", re.I)

QUALIFIER = re.compile(r"\b(?:senior|junior|principal|lead|associate|intern|chief|executive|certified|"
                       r"licensed|director|expert|intermediate|advanced|entry.level)\b", re.I)
ROLE = re.compile(r"\b(?:engineer|analyst|developer|scientist|manager|designer|coordinator|nurse|"
                  r"accountant|consultant|technician|specialist|architect|officer|administrator)\b", re.I)
PRACTICE = re.compile(r"\b(?:performed|conducted|carried out)\s+"
                      r"(?:(\w+(?:\s+\w+)?)\s+)?(testing|analysis|reviews?|monitoring|inspections?)\b", re.I)


def professional_terms(text):
    text = STYLE.sub(" ", text)
    # Accept nominalizations and equivalent constructions while keeping the
    # object, qualifiers and instruments attached to their own predicate.
    text = re.sub(r"\b(?:conducted|performed|carried out)\s+(?:a |an )?"
                  r"(analysis|review|inspection|validation|testing|evaluation) of\b", r"\1", text, flags=re.I)
    text = re.sub(r"\b(?:was|were) able to\b", "", text, flags=re.I)
    text = re.sub(r"\b(?:used|utilized) ([\w.+#-]+) to (build|implement|integrate)\b",
                  r"\2 using \1", text, flags=re.I)
    # 'performed service testing' and 'tested services' describe the same task.
    text = PRACTICE.sub(lambda m: m[2] + " " + (m[1] or ""), text)
    return terms(text)


def versions(value):
    return {(m[0].casefold(), version[1]) for m in TOOLS.finditer(value)
            if (version := re.match(r"\s+v?(\d+(?:\.\d+)*)\b(?!\s*(?:%|years?|months?|days?|hours?|users?))",
                                    value[m.end():], re.I))}


def route(value):
    """Bind explicit endpoints in either word order. Numeric baselines use metrics()."""
    parts = re.split(r"\b(from|into|to)\s+", value, flags=re.I)
    endpoints = {}
    for prep, tail in zip(parts[1::2], parts[2::2]):
        phrase = re.split(r"[,;]|\b(?:using|with|via|for|by|through|and|during)\b",
                          tail, maxsplit=1, flags=re.I)[0]
        words = terms(phrase)
        if words and not words[0][0].isdigit():
            endpoints["from" if prep.lower() == "from" else "to"] = tuple(words[:4])
    if "to" in endpoints and "from" not in endpoints and re.search(
            r"\b(?:migrat\w*|transferred|transferring|copied|copying|moved|moving|export\w*|import\w*)\b",
            parts[0], re.I):
        endpoints["from"] = tuple(professional_terms(parts[0])[1:])
    return (endpoints["from"], endpoints["to"]) if len(endpoints) == 2 else None


def facts(value):
    """A dependent result belongs to the preceding action, even after reordering."""
    value = " ".join(value.split())
    clauses = PREDICATE.split(value)
    separators = ["", *(m[0].strip().lower() for m in PREDICATE.finditer(value))]
    result = []
    for clause, sep in zip(clauses, separators):
        if not clause.strip():
            continue
        parent = None
        if result and (sep == "by" or (sep == "," and re.match(r"\w+ing\b", clause, re.I))):
            parent = result[-1][1]
        # Preserve the recipient of an instruction or delegation.
        target = re.match(r"(?:trained|coached|mentored|instructed|assigned)\s+(.+?)\s+to\b", clause, re.I)
        recipient = tuple(terms(target[1])) if target else None
        result.append((clause, set(professional_terms(clause)), route(clause), versions(clause),
                       (parent, recipient)))
    return result


def paired_objects(clause):
    """Protect shared-verb constructions such as 'APIs in Java and jobs in Python'."""
    marker = r"\b(?:using|with|in|via)\s+"
    parts = re.split(r"\s+and\s+", clause, flags=re.I)
    if len(parts) < 2 or not all(re.search(marker, part, re.I) for part in parts):
        return set()
    pairs = set()
    for part in parts:
        left, right = re.split(marker, part, maxsplit=1, flags=re.I)
        subject, tool = professional_terms(left), professional_terms(right)
        if subject and tool:
            pairs.add((subject[-1], tuple(tool)))
    return pairs


def amounts_by_object(clause):
    """Bind parallel counts even where no predefined business outcome is present."""
    if len(metrics(clause)) < 2:
        return None
    groups = [part for part in CLAUSE.split(clause) if METRIC.search(part)]
    if len(groups) < 2:
        # Preserve order for unsplit ranges and paired numbers.
        return metrics(clause)
    return {(frozenset(professional_terms(METRIC.sub(" ", part))), metrics(part)) for part in groups}


def relationship_reason(source, text, *, summary=False):
    remaining = facts(source)
    proposed = facts(text)
    # A single result can become a second sentence after the same action.
    split_result = (re.search(r"[.!?]\s+", text)
                    and [row[1] for row in remaining] == [row[1] for row in proposed]
                    and sum(row[4][0] is not None for row in remaining) == 1)
    for fragment, words, flow, tools, (parent, recipient) in proposed:
        if summary:
            words = words - SUMMARY_WORDS
        for i, (original, available, direction, versions_used, source_attachment) in enumerate(remaining):
            if not words <= available or (not summary and available - words):
                continue
            original_parent, original_recipient = source_attachment
            if recipient != original_recipient:
                continue
            if parent != original_parent and not (parent is None and (split_result or (summary and len(proposed) == 1))):
                continue
            if flow != direction or not tools <= versions_used:
                continue
            if paired_objects(original) != paired_objects(fragment):
                continue
            if not summary and tools != versions_used:
                continue
            if bool(TEAM.search(original)) != bool(TEAM.search(fragment)):
                continue
            if bool(OWNERSHIP.search(original)) != bool(OWNERSHIP.search(fragment)):
                continue
            if metric_reason(original, fragment, summary):
                continue
            if metrics(fragment) and amounts_by_object(original) != amounts_by_object(fragment):
                continue
            remaining.pop(i)
            break
        else:
            return "relationship"
    if remaining and not summary:
        return "missing_evidence"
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
    if versions(source) != versions(text):
        return "changed_numbers"
    if len(text) < len(source) * .45 or len(text) > max(120, len(source) * 2):
        return "length_guard"
    for name in re.findall(r"\b(?:[Aa]t|[Ff]or|[Pp]roject|[Cc]lient)\s+([A-Z]\w*(?:\s+[A-Z]\w*)*)", source):
        if not supported_skill(name, text):
            return "attribution"
    if any(not supported_skill(name, text) for name in TOOLS.findall(source) + SPECIALIZED.findall(source)):
        return "missing_technology"
    before, after = professional_terms(source), professional_terms(text)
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
    reason = relationship_reason(source, text)
    return "missing_evidence" if reason and set(before) - set(after) else reason


def safe_edit(source, text):
    return edit_reason(source, text) is None


def safe_to_replace_summary(original, replacement, sources):
    """Protect unique numbers and distinctions even when details move in the summary."""
    retained = Counter(metrics(replacement))
    for source in sources:
        retained.update(metrics(source))
    if Counter(metrics(original)) - retained:
        return False
    for sentence in re.split(r"(?<=[.!?])\s+", original):
        if re.search(r"\b(?:won|award\w*|patent\w*|first place|honou?rs|distinction)\b", sentence, re.I):
            facts = set(professional_terms(sentence)) - SUMMARY_WORDS
            if not any(facts <= set(professional_terms(row)) for row in [replacement, *sources]):
                return False
    return True


SUMMARY_WORDS = set("experience experienced background focus focused specializes specializing skills skilled "
                    "knowledge strengths hands practical professional include includes".split())


def safe_summary(evidence, text):
    """Check each sentence against resume facts only, never the job or priority hints."""
    if not text.strip() or len(text.split()) > 90 or UNSAFE.search(text):
        return False
    evidence, text = normalize_aliases(evidence), normalize_aliases(text)
    rows = [row for row in evidence.splitlines() if row.strip() and not NEGATION.search(row)]
    available = {term for row in rows for term in professional_terms(row)}
    if metric_reason(evidence, text, summary=True) or claim_reason(evidence, text):
        return False
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        facts = set(professional_terms(sentence)) - SUMMARY_WORDS
        if not facts or not facts <= available:
            return False
        # Lists of strengths can draw on multiple rows. Actions, ownership and
        # numbers must be attributable to a single source, including team scope.
        # A version in a skill list must be a supported pair, but isn't an
        # achievement that has to share a row with the candidate's title.
        pairs = versions(sentence)
        if any(not any(pair in versions(row) for row in rows) for pair in pairs):
            return False
        title = ROLE.search(sentence)
        if title and not any(set(professional_terms(sentence[:title.end()])) - SUMMARY_WORDS
                             <= set(professional_terms(row)) for row in rows):
            return False
        has_amount = len(metrics(sentence)) > len(pairs)
        if (has_amount or OWNERSHIP.search(sentence) or TEAM.search(sentence) or QUALIFIER.search(sentence) or route(sentence)
                or any(pattern.search(sentence) for pattern in CLAIMS)
                or any(w.endswith("ed") for w in facts)
                or facts.intersection(FORMS.values())):
            if not any(facts <= set(professional_terms(row)) and not metric_reason(row, sentence, summary=True)
                       and not relationship_reason(row, sentence, summary=True)
                       and not claim_reason(row, sentence)
                       and (not TEAM.search(row) or TEAM.search(sentence)) for row in rows):
                return False
    return True
