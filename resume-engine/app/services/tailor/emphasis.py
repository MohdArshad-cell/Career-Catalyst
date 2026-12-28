"""Choose short spans of approved text for consistent PDF and Word emphasis."""
import re

from .alignment import related_examples
from .validation import SPECIALIZED, TOOLS, supported_skill


RESULT = re.compile(
    r"(?<!\w)(?:sub-)?(?:[$€£₹]\d[\d,]{0,20}(?:\.\d+)?[KMB]?\b|"
    r"\d[\d,]{0,20}(?:\.\d+)?(?:%\+?|\+?\s*(?:ms|rps|seconds?|hours?|days?|users?|requests?|customers?|x)\b))",
    re.I,
)


class Emphasis:
    def __init__(self, job, skills, focus_terms):
        # Match full technology names before their aliases. Keep versions and
        # qualifiers visible even when the job only names the base technology.
        candidates = list(focus_terms)
        for item in skills or []:
            for term in re.split(r",\s*(?![^()]*\))", item.get("value") or ""):
                term = term.strip()
                candidates.append(term)
                candidates.append(re.sub(r"\s+(?:\(.*\)|v?\d+(?:\.\d+)*\+?)$", "", term, flags=re.I))
        candidates.extend(TOOLS.findall(job))
        # All-caps JD headings also match the acronym pattern. Limit this
        # fallback to technical identifiers already present in skill values.
        for item in skills or []:
            candidates.extend(SPECIALIZED.findall(item.get("value") or ""))
        self.priority = {}
        related = related_examples(job)
        for term in list(dict.fromkeys(candidates))[:256]:
            if len(self.priority) >= 64:
                break
            if term.casefold() in {"and", "the", "it", "in", "with", "on", "to", "for", "or", "as", "of"}:
                continue
            if (2 <= len(term) <= 48 and not term.isnumeric()
                    and (supported_skill(term, job) or term.casefold() in related)):
                self.priority.setdefault(term.casefold(), len(self.priority))
        terms = sorted(self.priority, key=len, reverse=True)
        self.pattern = (re.compile(r"(?<![\w+#])(?:" + "|".join(map(re.escape, terms)) + r")(?![\w+#])", re.I)
                        if terms else None)

    def runs(self, text, kind):
        """Return text and bold flags, preserving every original character."""
        spans = []
        if self.pattern:
            matches = {}
            for match in self.pattern.finditer(text):
                matches.setdefault(match.group().casefold(), match.span())
            limit = 2 if kind in {"summary", "skills"} else 1
            ranked = sorted(matches, key=lambda term: self.priority.get(term, 64))
            spans.extend(matches[term] for term in ranked[:limit])
        if kind == "bullet":
            result = RESULT.search(text)
            if result and all(result.end() <= start or result.start() >= end for start, end in spans):
                spans.append(result.span())
        cursor = 0
        for start, end in sorted(spans):
            if start > cursor:
                yield text[cursor:start], False
            yield text[start:end], True
            cursor = end
        if cursor < len(text):
            yield text[cursor:], False
