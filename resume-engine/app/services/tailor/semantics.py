"""Small local concept vectors. Similarity retrieves candidates, never proves a fact."""
from math import sqrt
import re

CONCEPTS = {
    "build": "build built building create created creating develop developed developing construct constructed",
    "reduce": "reduce reduced reducing cut decreased lower lowered",
    "improve": "improve improved improving optimize optimized optimise optimised enhance enhanced",
    "database": "database databases postgresql postgres mysql sql",
    "latency": "time times latency performance",
    "query": "query queries",
    "design": "design designed designing",
    "manage": "manage managed managing management",
    "deploy": "deploy deployed deploying deployment",
    "lead": "lead led leading leadership",
    "test": "test tested testing",
    "automate": "automate automated automation",
    "maintain": "maintain maintained maintaining maintenance",
}
VOCAB = {word: concept for concept, words in CONCEPTS.items() for word in words.split()}
STOP = set("and or of to the a an using with for by must have required experience through in on".split())


def vector(text):
    words = re.findall(r"[\w+#]+", text.casefold())
    return {VOCAB.get(w, w) for w in words if w not in STOP}


def similarity(left, right):
    a, b = vector(left), vector(right)
    return len(a & b) / sqrt(len(a) * len(b)) if a and b else 0.0
