"""Check attributed edits independently. Keep source facts when an edit fails."""
from collections import Counter
import re

METRIC = re.compile(
    r"(?<!\w)(?P<sign>[+\-\u2212])?\s*(?P<currency>[$\u20b9\u20ac\u00a3]|USD\s+|EUR\s+|GBP\s+|INR\s+)?"
    r"\s*(?P<value>\d+(?:,\d{3})*(?:\.\d+)?)"
    r"(?:\s*(?P<scale>thousand|million|billion|[kmb](?!\w)))?"
    r"(?:\s*(?P<unit>percentage points?|percent\b|%|milliseconds?|ms\b|seconds?|minutes?|hours?|"
    r"days?|weeks?|months?|years?|users?|requests?|customers?|kg\b|km\b))?", re.I
)


def metrics(text):
    """Capture signs, units and amounts independently of sentence order."""
    return tuple((
        (item["sign"] or "").replace("\u2212", "-"), (item["currency"] or "").strip().casefold(),
        item["value"].replace(",", ""), (item["scale"] or "").casefold(),
        (item["unit"] or "").casefold(),
    ) for item in METRIC.finditer(text))



UNSAFE = re.compile(r"[\r\n\\{}<>]|\*\*|\[private\]|https?://|@", re.I)
OWNERSHIP = re.compile(r"\b(lead|led|managed|owned|directed|spearheaded|supervised|headed|oversaw|independently|solely)\b", re.I)
TEAM = re.compile(r"\b(assisted|supported|helped|contributed|collaborat\w+|partnered|team|jointly|co-developed)\b", re.I)
CREDENTIAL = re.compile(r"\b(certified|licensed|phd|master['\u2019]?s|bachelor['\u2019]?s|principal|senior|director|chief|executive)\b", re.I)
SPECIALIZED = re.compile(r"(?<![\w+#])(?:[A-Z]{2,}[a-z]*|[A-Za-z]+[A-Z]\w*|[A-Za-z]+\.[A-Za-z]+|[A-Za-z]+[+#]+|[A-Za-z]+\d+)(?![\w+#])")
# Additional high-risk terms supplement detection of names from any domain.
TOOLS = re.compile(r"\b(?:python|java|golang|rust|react|kubernetes|docker|terraform|angular|kotlin|swift|"
                   r"tableau|excel|salesforce|sap|oracle|postgresql|mysql|spring boot|redis|figma|linux|azure|"
                   r"spark|django|flask|jenkins|kafka|git|pandas|pytorch|snowflake|databricks|revit|autocad)\b", re.I)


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
    if OWNERSHIP.search(text) and not OWNERSHIP.search(source):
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
    if not related(source, text):
        return False
    if re.search(r"\b(?:without|never|not|no)\b", source, re.I) and not re.search(
            r"\b(?:without|never|not|no)\b", text, re.I):
        return False
    if len(text) < len(source) * .45 or len(text) > max(120, len(source) * 2):
        return False
    if any(not supported_skill(term, text) for term in TOOLS.findall(source)):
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
