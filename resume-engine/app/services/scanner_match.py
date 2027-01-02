"""Local evidence matching for the ATS report. No resume text leaves this process."""
import re
from dataclasses import dataclass

from .tailor.alignment import EXAMPLES
from .tailor.validation import FORMS, NEGATION, normalize_aliases, supported_skill


# A specific example can support a broader requirement, never the reverse.
EXAMPLES_FOR = {
    **EXAMPLES,
    "unit test": ("junit", "pytest", "nunit", "jest"),
    "version control": ("git", "github", "gitlab", "mercurial", "subversion", "svn"),
    "containerization": ("docker", "podman"),
    "cloud platform": ("aws", "azure", "gcp"),
    "spring framework": ("spring boot", "spring mvc"),
    "spring boot": ("spring framework",),
    "sql": ("postgresql", "mysql", "sqlite", "sql server"),
    "nosql": ("mongodb", "dynamodb", "cassandra", "redis", "couchdb", "firestore"),
    "testing": ("unit test", "junit", "pytest", "mockito", "selenium", "testcontainers"),
    "backend services": ("rest api", "microservices", "backend engineer"),
    "microservices": ("microservice", "microservice architecture"),
    "distributed systems": ("distributed architecture", "distributed architectures", "microservices", "event-driven architecture"),
    "data analysis": ("exploratory data analysis", "pandas", "pivot tables"),
    "database optimization": ("index tuning", "query tuning", "query optimization"),
    "customer support": ("support tickets", "customer inquiries", "customer complaints"),
    "debugging": ("troubleshoot", "diagnosed", "debugged"),
    "cross-functional teams": ("cross-functional", "product managers", "design team"),
}
DATABASES = ("postgresql", "mysql", "sqlite", "mariadb", "sql server")
WORD = re.compile(r"\.?\w+(?:[.]\w+)*(?:\+\+|#)?")
FILLER = set("""
a an the of for to from in with using use used via by and into on as at through
ability able experience experienced knowledge familiarity familiar proficiency proficient
understanding skilled skills skill expertise working hands practical strong excellent good
solid demonstrated proven required preferred including effectively advanced basic
""".split())
# Restrict equivalence to morphology and common task wording. Leadership and
# assistance, testing and production, product names and versions stay distinct.
ACTIONS = {form: root for form, root in FORMS.items() if root in {
    "built", "optimized", "designed", "integrated", "tested", "reviewed", "maintained",
    "wrote", "prepared", "managed", "configured", "coordinated", "monitored", "resolved",
    "analyzed", "delivered", "documented", "automated", "collaborated", "validated",
    "researched", "reported", "led", "diagnosed", "processed", "improved", "reduced",
}}
for root, variants in {
    "built": "create develop builds develops implements",
    "monitored": "monitor", "maintained": "maintain", "tested": "test tests",
    "optimized": "optimize optimise optimisation", "written": "write writes wrote writing written",
    "resolved": "resolve resolves resolution", "managed": "manage management",
    "collaborated": "collaborate collaboration collaborating partnered",
    "analyzed": "analyze analyse analysing", "documented": "document documentation",
    "designed": "designs", "reviewed": "review", "led": "lead leadership",
    "prepared": "prepare", "configured": "configure configuration",
    "deployed": "deploy deployment deploying", "debug": "debugged debugging",
    "investigate": "investigated investigation investigating", "support": "supported supporting",
    "improved": "improve improvement", "communicate": "communication communicated communicating",
    "coordinated": "coordinate coordination", "assisted": "assist assisting",
}.items():
    ACTIONS.update(dict.fromkeys([root, *variants.split()], root))
VERBS = set(ACTIONS.values())
NOUNS = set("""
issue service query feature application component requirement product manager ticket report
dashboard customer user client transaction model dataset system database process tool
pipeline workflow experiment result standard platform stakeholder team endpoint project
integration bug error test design operation campaign document technology metric solution
""".split())
PLURALS = {n + "s": n for n in NOUNS}
PLURALS.update(queries="query", technologies="technology", processes="process")
TOKEN_BREAK = re.compile(r"(?:[.!?;]\s+|\s+(?:but|however)\s+)")
VERSION = re.compile(r"(?<=\w)\s+v(?=\d)")


def canonical(value):
    # Resolve dotted framework names before the shared JS alias expands.
    text = re.sub(r"\b(react|vue)\.?js\b", r"\1", value.casefold())
    text = normalize_aliases(text).casefold()
    text = re.sub(r"\bunit (testing|tests?)\b", "unit test", text)
    text = re.sub(r"\b(?:troubleshoot(?:ing)?|troubleshot)\b", "troubleshoot", text)
    text = re.sub(r"\bcustomer service\b", "customer support", text)
    text = re.sub(r"\bpowerbi\b", "power bi", text)
    text = re.sub(r"\b(?:continuous delivery|continuous deployment)\b", "cd", text)
    text = re.sub(r"\bci\s*(?:/|and)\s*cd\b", "ci/cd", text)
    text = re.sub(r"\brest (?:web services?|endpoints?)\b", "rest api", text)
    text = re.sub(r"\b(?:version control systems?|source control|source code management)\b", "version control", text)
    text = re.sub(r"\b(?:continuous integration and continuous delivery|ci[- ]cd)\b", "ci/cd", text)
    text = re.sub(r"\b(?:optimisation|tuning)\b", "optimization", text)
    text = re.sub(r"\bdistributed architectures?\b", "distributed systems", text)
    text = re.sub(r"\b(?:team leadership|leadership of a team)\b", "lead a team", text)
    text = re.sub(r"\brelational databases\b", "relational database", text)
    text = re.sub(r"\b(?:bachelor(?:['’]?s)?(?: degree)?|b\.?sc|b\.?tech|b\.?s)\b", "bachelor", text)
    text = re.sub(r"\b(?:master(?:['’]?s)?(?: degree)?|m\.?sc|m\.?tech)\b", "master", text)
    text = re.sub(r"\b(?:gcp|google cloud platform)\b", "google cloud", text)
    text = re.sub(r"\b(?:cross functional|cross[-‑–]functional)\b", "cross-functional", text)
    text = re.sub(r"\b(?:worked|working) (?:closely )?with\b", "collaborated with", text)
    text = re.sub(r"\b(?:core java|java se)\b", "java", text)
    return VERSION.sub(" ", " ".join(text.split()))


def concepts(text):
    words = [PLURALS.get(word, word) for word in WORD.findall(text) if word not in FILLER]
    return frozenset(ACTIONS.get(word, word) for word in words)


def has_term(name, text):
    if not supported_skill(name, text):
        return False
    if re.search(r"\d$", name):
        return bool(re.search(r"(?<![\w+#])" + re.escape(name) + r"(?![\w+#]|\.\d)", text))
    return True


@dataclass
class Passage:
    row: dict
    parts: list[tuple[str, frozenset[str]]]
    stack: frozenset
    work: bool


def passages(rows):
    """Build once per request. Never pool words from unrelated bullets or employers."""
    result = []
    for row in rows:
        text = canonical(row["text"])
        work = (row["kind"] == "bullet" and row["section"] in
                {"projects", "experience", "custom", "custom_sections", "achievements"}
                and len(text.split()) >= 3 and not re.match(
                    r"^(?:skills|tools|stack|technologies|languages|frameworks)\s*:", text)
                and not re.fullmatch(r"[\w.+#/-]+(?:\s*[,|]\s*[\w.+#/-]+)+[.]?", text))
        parts = []
        for sentence in TOKEN_BREAK.split(text):
            if re.search(r"\b(?:want to|plan to|hoping to|interested in|looking to|aspiring|wish to|learning to)\b", sentence):
                continue
            if negative := NEGATION.search(sentence):
                sentence = sentence[:negative.start()].strip()
            if sentence:
                parts.append((sentence, concepts(sentence)))
        if not parts:
            continue
        stack = canonical(row.get("technologies") or "")
        result.append(Passage(row, parts, concepts(stack) if not NEGATION.search(stack) else frozenset(), work))
    return sorted(result, key=lambda entry: not entry.work)


def wording_match(need, words, passage):
    """Return how this one passage supports a paraphrase, without guessing missing tools."""
    if not need or any(w[0].isdigit() for w in need):
        return None
    if need <= words:
        return "The same capability is documented with different wording."
    if not passage.work:
        return None
    missing = need - words
    shared = need & words
    languages = {"python", "java", "javascript", "c++", "c#", "go", "rust", "kotlin", "typescript", "php"}
    if missing & languages and (words & languages) - need:
        return None
    if missing <= passage.stack and shared & VERBS and shared - VERBS:
        return "The bullet describes the task and the project lists the requested technology."
    return None
