"""Check attributed edits independently. Keep source facts when an edit fails."""
from collections import Counter
from dataclasses import dataclass
import re

METRIC = re.compile(
    r"(?<!\w)(?P<sign>[<>]=?|[+\-\u2212])?\s*(?P<currency>[$\u20b9\u20ac\u00a3]|USD\s+|EUR\s+|GBP\s+|INR\s+)?"
    r"\s*(?P<value>\d+(?:,\d{3})*(?:\.\d+)?)"
    r"(?:\s*(?P<scale>thousand|million|billion|[kmb](?!\w)))?"
    r"(?P<lower>\+)?"
    r"(?:\s*(?P<unit>percentage points?|percent\b|%|milliseconds?|ms\b|seconds?|minutes?|hours?|"
    r"days?|weeks?|months?|years?|users?|requests?|customers?|kg\b|km\b|[kmgt]b\b|rps\b|tps\b|"
    r"secs?\b|mins?\b|hrs?\b|s\b|x\b|×))?(?P<plus>\+)?", re.I
)


DECREASE = re.compile(r"\b(?:reduc\w*|cut(?:ting|s)?|lower\w*|decreas\w*|drop\w*|declin\w*|"
                      r"shorten\w*|trim\w*|slashed|shrank|fell|fewer|less|down|sav(?:ed|ing[s]?))\b", re.I)
INCREASE = re.compile(r"\b(?:increas\w*|rais\w*|boost\w*|grew|grow\w*|lift\w*|gain\w*|"
                      r"expand\w*|rose|ris[ei]\w*|higher|more|up)\b", re.I)
OUTCOME = re.compile(
    r"\b(?:(?P<latency>latenc(?:y|ies)|response times?)|(?P<cost>costs?|expenses?|spending|expenditure)"
    r"|(?P<revenue>revenues?)|(?P<profit>profits?)|(?P<error>errors?|failures?|defects?)"
    r"|(?P<reads>(?:database )?reads?)|(?P<throughput>throughput)|(?P<availability>uptime|availability)|(?P<downtime>downtime)"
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
    for clause in CLAUSE.split(normalize_aliases(text)):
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
            if outcome == "latency":
                percentile = re.search(r"\bp\d{1,3}\b", clause, re.I)
                if percentile:
                    outcome += ":" + percentile[0].lower()
            direction = min(directions, key=lambda pair: distance(pair[0]))[1] if directions else 0
            unit = (item["unit"] or "").casefold()
            # A baseline, endpoint and relative change are different claims.
            bound = re.search(r"\b(from|to)\s*$", clause[max(0, item.start()-10):item.start()], re.I)
            result.append(((item["sign"] or "").replace("\u2212", "-"),
                           (item["currency"] or "").strip().casefold(),
                           item["value"].replace(",", ""), (item["scale"] or "").casefold(),
                           UNIT_ALIASES.get(unit, unit), item["lower"] or item["plus"], outcome, direction,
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
                   r"micrometer|prometheus|grafana|lua|groq|gemini|aws|gcp|mongodb|sqlite|nodejs|typescript|javascript|"
                   r"fastapi|supabase|graphql|elasticsearch|flutter|php|scala|ruby|sql|html|css|onnx runtime|xgboost|spring security)\b", re.I)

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
    "large language model": "llm",
    "large language models": "llm", "application programming interface": "api",
    "application programming interfaces": "api", "role-based access control": "rbac",
    "role based access control": "rbac", "json web token": "jwt", "json web tokens": "jwt",
    "jwts": "jwt",
    "utilizing": "using", "utilized": "used",
    "restful": "rest", "apis": "api", "postgres": "postgresql", "k8s": "kubernetes",
    "node.js": "nodejs", "js": "javascript", "amazon web services": "aws",
    "continuous integration": "ci", "response times": "latency", "response time": "latency",
    "springboot": "spring boot", "llms": "llm", "percent": "%", "milliseconds": "ms",
    "millisecond": "ms", "seconds": "s", "minutes": "min", "hours": "hr",
}
# Canonicalize short and long spellings in both directions, including casing.
ALIASES.update({v: v for v in ("llm", "api", "rbac", "jwt", "ci", "rest")})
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
    ("orchestrated", "orchestrating"), ("processed", "processing", "processes"),
    ("handled", "handling", "handles"), ("scored", "scoring"),
) for term in group}
NEGATION = re.compile(r"\b(?:no|not|never|without|lack\w*|unable|except|excluding)\b", re.I)


def normalize_aliases(text):
    text = ALIAS.sub(lambda m: ALIASES[m[0].casefold()], text)
    text = re.sub(r"(?<![\w.,])\d{1,3}(?:,\d{3})+(?!\d|,\d)", lambda m: m[0].replace(",", ""), text)
    # Normalize number, comparator and dimension independently. A lower
    # bound may precede the unit (5000+ RPS) or follow it (70%+).
    text = re.sub(r"\b(?:sub[- ]|(?:under|less than)\s+)(?=\d)", "<", text, flags=re.I)
    text = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)[ -]percentile\b", r"p\1", text, flags=re.I)
    text = re.sub(r"\b(request|transaction)s?\s+(?:per|/)\s+(?:second|sec|s)\b",
                  lambda m: m[1][0].lower() + "ps", text, flags=re.I)
    text = re.sub(r"\b[rt]ps\b", lambda m: m[0].lower(), text, flags=re.I)
    text = re.sub(r"\b(?:over|more than)\s+(?=\d)", ">", text, flags=re.I)
    text = re.sub(r"([<>]=?)\s+(?=\d)", r"\1", text)
    text = re.sub(r"(?<=\d)\s*(milliseconds?|ms|percent|%)(?!\w)",
                  lambda m: " " + UNIT_ALIASES.get(m[1].lower(), m[1].lower()), text, flags=re.I)
    # Collapse only a redundant, known expansion, not arbitrary parentheticals.
    return re.sub(r"\b(api|[rt]ps|llm|rbac|jwt|p\d+) \(\1\)", r"\1", text, flags=re.I)


def terms(text):
    """Keep even unfamiliar lowercase nouns, compounds, version numbers and C++/C#."""
    return [FORMS.get(word, word) for word in TOKEN.findall(normalize_aliases(text).casefold())
            if word not in GRAMMAR]


def metric_reason(source, text, summary=False, *, amounts=None):
    original, proposed = Counter(metrics(source) if amounts is None else amounts), Counter(metrics(text))
    if proposed - original:
        return "changed_numbers"
    if not summary and original - proposed:
        return "missing_metrics"
    return None


def technical_names(text):
    # Typography alone does not make a capitalized action or filler word a tool.
    # Unfamiliar names and factual nouns are still checked by the claim matcher.
    return set(TOOLS.findall(text)) | {
        token for token in SPECIALIZED.findall(text)
        if token.casefold() not in GRAMMAR and token.casefold() not in FORMS
    }


def claim_reason(source, text, *, bullet=False):
    # metric_reason checks the comparator together with its amount and outcome.
    # Still reject markup and any comparator outside a recognized numeric bound.
    checked = re.sub(r"(?<![\w<>])[<>]=?(?=\d)", "", text)
    if bullet:
        literal = re.compile(r"(?<![\w.])@[A-Za-z_]\w*")
        if Counter(literal.findall(source)) != Counter(literal.findall(text)):
            return "unsafe_format"
        checked = literal.sub("", checked)
    if not text.strip() or UNSAFE.search(checked):
        return "unsafe_format"
    if any(not supported_skill(term, source) for term in OWNERSHIP.findall(text)
           if term.lower() not in ownership_terms(source)):
        return "ownership"
    if TEAM.search(text) and not TEAM.search(source):
        return "ownership"
    if any(pattern.search(text) and not pattern.search(source) for pattern in CLAIMS):
        return "responsibility"
    if (DECREASE.search(text) and not DECREASE.search(source)) or (
            INCREASE.search(text) and not INCREASE.search(source)):
        return "semantic_mismatch"
    names = technical_names(text) | set(CREDENTIAL.findall(text))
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
    r"(?!spring\b|using\b|including\b)\w{3,}(?:ed|ing))\b)", re.I)

QUALIFIER = re.compile(r"\b(?:senior|junior|principal|lead|associate|intern|chief|executive|certified|"
                       r"licensed|director|expert|intermediate|advanced|entry.level)\b", re.I)
ROLE = re.compile(r"\b(?:engineer|analyst|developer|scientist|manager|designer|coordinator|nurse|"
                  r"accountant|consultant|technician|specialist|architect|officer|administrator)\b", re.I)
PRACTICE = re.compile(r"\b(?:performed|conducted|carried out)\s+"
                      r"(?:(\w+(?:\s+\w+)?)\s+)?(testing|analysis|reviews?|monitoring|inspections?)\b", re.I)


def professional_terms(text):
    text = STYLE.sub(" ", text)
    # A light verb with an object nominalization can be recast as an
    # active verb. Keep the object for comparison with the original.
    def active(match):
        modifiers, obj, action = match.groups()
        if re.search(r"\d", modifiers) or TOOLS.fullmatch(obj) or SPECIALIZED.fullmatch(obj):
            return match[0]
        return " ".join([action, modifiers, obj])

    text = re.sub(r"\b(?:executing|executed|performing|conducting)\s+"
                  r"((?:[\w-]+\s+){0,2})(\w+)\s+(\w+ing)\b", active, text, flags=re.I)
    # Discard editorial framing without erasing modal verbs or qualifications.
    text = re.sub(r"\b(?:in charge of|involved in|as part of the role|for the purpose of|"
                  r"in an effort to|the task of)\b", " ", text, flags=re.I)
    # Separate purpose and collaboration framing from the duty itself.
    text = re.sub(r"\bbetween different\b", "between", text, flags=re.I)
    if re.search(r"\b(?:team|assisted|supported|helped)\b", text, re.I):
        text = re.sub(r"\bin collaboration with\b", "with", text, flags=re.I)
    # Accept nominalizations and equivalent constructions while keeping the
    # object, qualifiers and instruments attached to their own predicate.
    text = re.sub(r"\b(?:conducted|performed|carried out)\s+(?:a |an )?"
                  r"(analysis|review|inspection|validation|testing|evaluation) of\b", r"\1", text, flags=re.I)
    text = re.sub(r"\b(?:was|were) able to\b", "", text, flags=re.I)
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
    if ("to" in endpoints and "from" not in endpoints
            and not re.search(r"\bto\s+(?:support|enable|facilitate|improve|reduce|increase)\b", value, re.I)
            and re.search(
            r"\b(?:integrat\w*|migrat\w*|transferred|transferring|copied|copying|moved|moving|export\w*|import\w*)\b",
            parts[0], re.I)):
        endpoints["from"] = tuple(professional_terms(parts[0])[1:])
    return (endpoints["from"], endpoints["to"]) if len(endpoints) == 2 else None


@dataclass(frozen=True)
class Claim:
    text: str
    anchors: frozenset
    action: str
    endpoints: tuple | None
    versions: frozenset
    parallel: frozenset
    parent: frozenset | None
    recipient: tuple | None
    scope: tuple
    negated: tuple


def action_root(word):
    """Compare inflections at a predicate, never stem tools, names or versions."""
    if len(word) > 5 and word.endswith(("ing", "ed")):
        stem = word[:-3] if word.endswith("ing") else word[:-2]
        return stem[:-1] if stem[-1] == stem[-2] else stem
    return word


# Only presentation modifiers can disappear. Never infer a new modifier,
# technical qualification or degree of responsibility on the candidate side.
EDITORIAL = frozenset("rapid swift seamless robust efficient effective underlying various numerous "
                       "successfully effectively proactively carefully consistently".split())


def purpose_action(match):
    """Resolve a purpose construction only for a recognized action."""
    verb = match[1].casefold()
    if verb in {"enable", "support", "facilitate"}:
        return "to enable"
    if verb in {"eliminate", "prevent", "avoid"}:
        return "to prevent"
    # Inflect the infinitive against the existing action vocabulary. Do not
    # stem arbitrary nouns, products or the object following the predicate.
    for form in (verb, verb + "ing", verb.removesuffix("e") + "ing"):
        if form.endswith("ing") and form in FORMS:
            return "to " + FORMS[form]
    return match[0]


def concepts(text):
    """Project a claim onto predicate and arguments without prose scaffolding."""
    text = re.sub(r"\b(?:for (?=\w+ing\b)|to )([a-z]{4,})(?=\s+[a-z])", purpose_action, text)
    words = professional_terms(text)
    # An explicitly named database already identifies its type.
    products = {"mongodb", "postgresql", "mysql", "sqlite"}
    return [word for i, word in enumerate(words)
            if not (word == "database" and i and words[i-1] in products)]


def anchors(text):
    words = concepts(text)
    if words:
        words[0] = action_root(words[0])
    return frozenset(words), words[0] if words else ""


def source_abbreviations(source, text):
    """Derive reusable terminology only from an explicit expansion in this bullet."""
    for match in re.finditer(r"\(([A-Z][A-Z0-9]{1,8}s?)\)", source):
        initials = match[1].removesuffix("s")
        words = source[:match.start()].split()[-len(initials):]
        if len(words) != len(initials) or "".join(w[0].upper() for w in words) != initials:
            continue
        phrase = " ".join(words)
        combined = phrase + " " + match[0]
        if combined in source and supported_skill(match[1], text):
            source = source.replace(combined, match[1])
            text = text.replace(combined, match[1])
    return source, text


def parallel_objects(clause):
    """Associate each coordinated noun phrase with its own modifiers and tool."""
    # A list introduced by "using" is an instrument of this predicate.
    # Keep the object separate from the first tool so list order is immaterial.
    instruments = re.fullmatch(r"(.+?)\s+(?:using|via|with)\s+(.+?)\.?", clause, re.I)
    if instruments:
        names = re.split(r",\s*(?:and\s+)?|\s+and\s+", instruments[2], flags=re.I)
        if len(names) > 1 and all(TOOLS.fullmatch(name) or SPECIALIZED.fullmatch(name) for name in names):
            return frozenset({("object", *professional_terms(instruments[1])[1:]),
                              *(("tool", name.casefold()) for name in names)})
    # A shared temporal qualifier belongs to the monitoring action, not
    # whichever signal happened to be last in a list.
    if re.match(r"monitor(?:ed|ing)\b", clause, re.I):
        clause = re.sub(r"\s+in real time\.?$", "", clause, flags=re.I)
    parts = re.split(r"\s+(?:and|or)\s+|,\s*(?:and\s+)?", clause, flags=re.I)
    if len(parts) < 2:
        return frozenset()
    groups = []
    for i, part in enumerate(parts):
        words = [w for w in concepts(part) if w not in EDITORIAL]
        if not i and words:
            words = words[1:]  # The shared action is protected by the parent claim.
        if words:
            groups.append(tuple(words))
    if len(groups) < 2:
        return frozenset()
    # Lists of distinct tools can move as units. Compound modifiers cannot move
    # between objects, even for tools unseen in the vocabulary.
    return frozenset(groups)


def ownership_terms(text):
    """Preserve scope for inflected forms such as managing and managed."""
    found = {m.casefold() for m in OWNERSHIP.findall(text)}
    for term in terms(text):
        if OWNERSHIP.fullmatch(term):
            found.add(term)
    return found


def negated_objects(value):
    """A rewrite may change the rest of a sentence but not what was excluded."""
    return tuple(tuple(concepts(re.split(r"[,;.]|\b(?:using|via|with|by|for)\b",
                                         value[m.end():], maxsplit=1, flags=re.I)[0]))
                 for m in NEGATION.finditer(value))


def active_voice(value):
    """Move an agentless passive's object behind its verb before splitting actions."""
    # A named actor, conditional, negation or collaborator is never disposable.
    if not re.search(r"\b(?:was|were)\b", value, re.I) or re.search(
            r"\bby\s+(?![<>$+\d])", value, re.I) or TEAM.search(value) or NEGATION.search(value):
        return value
    return re.sub(r"(^|[.;,]\s+|\band\s+)((?:(?!and\b|was\b|were\b)[\w-]+\s+){1,7})"
                  r"(?:was|were)\s+(\w+ed|built|written|sent|cut)\b",
                  lambda m: m[1] + ("wrote" if m[3].lower() == "written" else m[3]) + " " + m[2].strip(),
                  value, flags=re.I)


def facts(value):
    """Keep independent tasks movable, but bind results and recipients locally."""
    value = active_voice(" ".join(value.split()))
    # Extract task identity separately from the sentence opening. An introductory
    # instrument or purpose clause is presentation, not a new responsibility.
    # A fronted instrument list belongs to the first action, never its result.
    method = re.match(r"^used ([^.;]{1,90}?) to ([a-z]+) (.+)$", value, re.I)
    if method and not (TEAM.search(method[1]) or OWNERSHIP.search(method[1]) or PREDICATE.search(method[1])):
        # Inflect a known action only. Never infer an achieved result from a
        # purpose such as "used a dashboard to reduce delays".
        verb = method[2].lower()
        action = next((FORMS[w] for w in (verb + "ed", verb + "d", verb + "ing", verb)
                       if w in FORMS), None)
        if action and not (DECREASE.search(action) or INCREASE.search(action) or action == "improved"):
            value = f"Using {method[1]}, {action} {method[3]}"
    front = re.match(r"^(?:using|with|via)\s+(.+?),\s*((?:built|wrote|\w+ed)\b.+)$", value, re.I)
    if front:
        boundary = PREDICATE.search(front[2])
        end = boundary.start() if boundary else len(front[2].rstrip("."))
        value = front[2][:end] + " using " + front[1] + front[2][end:]
    # Invert an explicit cause/result pair. Preserve the attachment,
    # and never move an outcome between multiple actions or collaborators.
    inverse = re.fullmatch(r"(reduced|cut|lowered|increased|boosted|improved) ([^,;]+?) (?:by|through) "
                           r"((?!using\b|including\b)\w{4,}ing .+)", value, re.I)
    if inverse:
        # One cause may have a second explicit result. Keep it attached to
        # that cause. Never invert across independent actions or team scopes.
        cause = inverse[3].rstrip(".")
        sibling = re.fullmatch(r"(.+?), ((?:optimizing|improving|reducing|increasing) [^,;]+)", cause, re.I)
        if PREDICATE.search(cause) and (not sibling or len(PREDICATE.findall(cause)) != 1):
            inverse = None
    if inverse:
        verb = {"reduced": "reducing", "cut": "cutting", "lowered": "reducing",
                "increased": "increasing", "boosted": "increasing", "improved": "improving"}[inverse[1].lower()]
        connector = " and " if sibling else ", "
        value = f"{cause}{connector}{verb} {inverse[2]}"
    clauses = PREDICATE.split(value)
    separators = ["", *(m[0].strip().lower() for m in PREDICATE.finditer(value))]
    result = []
    for clause, sep in zip(clauses, separators):
        if not clause.strip():
            continue
        parent = None
        if result and (sep == "by" or (sep == "," and re.match(r"\w+ing\b", clause, re.I))):
            parent = result[-1].anchors
        target = re.match(r"(?:trained|coached|mentored|instructed|assigned)\s+(.+?)\s+to\b", clause, re.I)
        recipient = tuple(terms(target[1])) if target else None
        scope = (bool(TEAM.search(clause)), frozenset(ownership_terms(clause)),
                 bool(NEGATION.search(clause)), bool(re.search(r"\bor\b", clause, re.I)))
        result.append(Claim(clause, *anchors(clause), route(clause), frozenset(versions(clause)),
                            parallel_objects(clause), parent, recipient, scope, negated_objects(clause)))
    return result


def amounts_by_object(clause):
    """Bind parallel counts even where no predefined business outcome is present."""
    if len(metrics(clause)) < 2:
        return None
    groups = [part for part in CLAUSE.split(clause) if METRIC.search(part)]
    if len(groups) < 2:
        # Preserve order for unsplit ranges and paired numbers.
        return metrics(clause)
    return {(frozenset(professional_terms(METRIC.sub(" ", part))), metrics(part)) for part in groups}


def object_difference(old, new, summary):
    """Check action arguments, allowing noun inflection during a grammatical recast.

    An unknown noun is evidence, not a similarity score. Never stem a product,
    number, actor, version or a quantified count.
    """
    wanted = new.anchors - SUMMARY_WORDS if summary else new.anchors
    added = set(wanted - old.anchors)
    missing = set(old.anchors - wanted)
    if (added and missing and old.action == new.action and not metrics(old.text)
            and re.search(r"\b(?:execut|perform|conduct)\w*\b", old.text + " " + new.text, re.I)):
        for word in tuple(added):
            if word == new.action or not word.isalpha() or len(word) < 4:
                continue
            counterpart = word[:-1] if word.endswith("s") else word + "s"
            if counterpart in missing and not TOOLS.fullmatch(counterpart):
                missing.remove(counterpart)
                added.remove(word)
    if added:
        return "unsupported_capability"
    if not summary and missing - EDITORIAL:
        return "missing_evidence"
    return None


def relationship_reason(source, text, *, summary=False, claims=None):
    """Match a proposed action to one source action, never to pooled resume evidence."""
    originals, candidates = (facts(source) if claims is None else claims), facts(text)
    remaining = list(enumerate(originals))
    for pos, new in enumerate(candidates):
        cause = "relationship"
        for i, (index, old) in enumerate(remaining):
            if old.recipient != new.recipient or old.endpoints != new.endpoints:
                continue
            if old.negated != new.negated:
                cause = "semantic_mismatch"
                continue
            if old.scope != new.scope:
                cause = "ownership" if old.scope[:2] != new.scope[:2] else "semantic_mismatch"
                continue
            if old.parent != new.parent:
                old_prior = originals[index-1].anchors if index else None
                new_prior = candidates[pos-1].anchors if pos else None
                # An explicit result can stand alone after its cause. The converse
                # would invent causality between previously independent actions.
                coordinated = (index and re.search(r"\band\s+" + re.escape(old.text), source, re.I)
                               and not (metrics(new.text) or DECREASE.search(new.text)
                                        or INCREASE.search(new.text)))
                same_attachment = (old.parent is not None or coordinated) and old_prior == new_prior
                if not same_attachment and not (summary and len(candidates) == 1 and new.parent is None):
                    continue
            if not new.versions <= old.versions or (not summary and old.versions != new.versions):
                continue
            if metric_reason(old.text, new.text, summary):
                continue
            if metrics(new.text) and amounts_by_object(old.text) != amounts_by_object(new.text):
                continue
            difference = object_difference(old, new, summary)
            if difference:
                if len(originals) == 1:
                    cause = difference
                continue
            if old.parallel != new.parallel and (not summary or new.parallel):
                continue
            if old.action != new.action and not summary:
                continue
            remaining.pop(i)
            break
        else:
            return cause
    return "missing_evidence" if remaining and not summary else None


@dataclass(frozen=True)
class BulletFacts:
    """Local constraints for exactly one source ID. Never pool entries or consult the JD."""
    source: str
    claims: tuple[Claim, ...]
    amounts: tuple
    names: frozenset
    ticket_inventory: bool
    metric_labels: tuple[str, ...]


def claim_language(value, ticket_inventory):
    """Normalize constructions with a known object, not isolated synonyms."""
    value = normalize_aliases(value)
    # Compare quantities by dimension within a claim. The rate unit and
    # comparator remain in metrics(), including in reordered sentences.
    value = re.sub(r"\bwithout (\w+ing) (?:anomalies|incidents)\b", r"without \1", value, flags=re.I)
    value = re.sub(r"\bjob (?:assignment|allocation)(?= queues?\b)", "job allocation", value, flags=re.I)
    value = re.sub(r"\b(?:at|under|during) peak (?:concurrent load|concurrency)\b",
                   "at peak concurrency", value, flags=re.I)
    if ticket_inventory:
        value = re.sub(r"\bprevent(?:ing|ed)? (?:overselling tickets|ticket overselling)\b",
                       lambda m: m[0].split()[0] + " inventory oversubscription", value, flags=re.I)
    # Splitting off a method as "Used X to ..." preserves its instrument.
    return re.sub(r"\. Used (?=[^.;]+ (?:to|for) \w+)", ", using ", value)


def protect_bullet(source, context=""):
    tickets = bool(re.search(r"\btickets?\b", context + " " + source, re.I)
                   and re.search(r"\b(?:booking|tickets?)\b", source, re.I)
                   and not re.search(r"\b(?:room|hotel|vehicle|seat|product) inventory\b", source, re.I))
    value = claim_language(source, tickets)
    labels = tuple(dict.fromkeys(match[0].strip() for match in METRIC.finditer(value)))
    return BulletFacts(value, tuple(facts(value)), metrics(value), frozenset(technical_names(value)), tickets, labels)


def edit_reason(source, text, *, protected=None):
    """Hard evidence checks only. Writing quality and pricing are downstream."""
    proof = protected or protect_bullet(source)
    source, text = proof.source, claim_language(text, proof.ticket_inventory)
    if "(" in source:
        source, text = source_abbreviations(source, text)
        if source != proof.source:
            proof = protect_bullet(source)
    reason = metric_reason(source, text, amounts=proof.amounts) or claim_reason(source, text, bullet=True)
    if reason:
        return reason
    if bool(NEGATION.search(source)) != bool(NEGATION.search(text)):
        return "semantic_mismatch"
    if not all(supported_skill(name, text) for name in proof.names):
        return "missing_technology"
    return relationship_reason(source, text, claims=proof.claims)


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
        if re.search(r"\b(?:won|award\w*|patent\w*|first place|honou?rs|distinction|certified|licensed|accredited)\b", sentence, re.I):
            facts = set(professional_terms(sentence)) - SUMMARY_WORDS
            if not any(facts <= set(professional_terms(row)) for row in [replacement, *sources]):
                return False
    return True


SUMMARY_WORDS = set("experience experienced background focus focused specializes specializing skills skilled "
                    "knowledge strengths hands practical professional include includes".split())


def supported_overview(sentence, rows):
    """A role and a list of skills need not reside in the same resume entry.

    Only match an actual identity and literal skills. Do not split a work claim,
    quantified outcome or duration into a collection of individually valid words.
    """
    match = re.fullmatch(r"(.{2,80}?) (?:specializing in|focused on|(?:experienced|skilled) in|"
                         r"with (?:hands[- ]on )?(?:skills|experience|expertise|a background) "
                         r"(?:in|using|with)) (.+?)\.?", sentence, re.I)
    if not match or not any(row.rstrip(".").casefold() == match[1].casefold() for row in rows):
        return False
    items = re.split(r",\s*(?:and\s+)?|\s+and\s+", match[2], flags=re.I)
    return bool(items) and all(
        not OWNERSHIP.search(item) and not TEAM.search(item) and not QUALIFIER.search(item)
        and not re.search(r"^(?:built|wrote|led|\w+ed)\s", item, re.I)
        and len(metrics(item)) <= len(versions(item))
        and not re.search(r"\b(?:years?|months?)\b|[%$]", item, re.I)
        and any(supported_skill(item, row) for row in rows)
        for item in items)


def safe_summary(evidence, text):
    """Check each sentence against resume facts only, never the job or priority hints."""
    if not text.strip() or len(text.split()) > 90:
        return False
    evidence, text = normalize_aliases(evidence), normalize_aliases(text)
    rows = [row for row in evidence.splitlines() if row.strip() and not NEGATION.search(row)]
    if metric_reason(evidence, text, summary=True) or claim_reason(evidence, text):
        return False
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if supported_overview(sentence, rows):
            continue
        facts = set(professional_terms(sentence)) - SUMMARY_WORDS
        if not facts:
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
            # Independently stated accomplishments may have different sources.
            # Never split dependent results, causes or scoped team statements.
            clauses = [sentence]
            if (re.match(r"^(?:built|cut|wrote|\w+ed)\s", sentence, re.I)
                    and not (TEAM.search(sentence) or OWNERSHIP.search(sentence) or title or route(sentence)
                             or re.search(r"\b(?:at|for|within|during)\s+[A-Z]", sentence))):
                clauses = re.split(r"(?:;\s+|\s+and\s+)(?=(?:built|cut|wrote|\w+ed)\s)", sentence, flags=re.I)
            for clause in clauses:
                if not any(not metric_reason(row, clause, summary=True)
                           and not claim_reason(row, clause)
                           and not relationship_reason(row, clause, summary=True)
                           and (not TEAM.search(row) or TEAM.search(clause)) for row in rows):
                    return False
        elif not all(any(term in professional_terms(row) for row in rows) for term in facts):
            return False
    return True
