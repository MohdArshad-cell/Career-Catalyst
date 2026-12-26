"""Conservative factual checks for bounded resume patches."""
from collections import Counter
from copy import deepcopy
import re

from .rewrite import Patch

TOKEN = re.compile(r"[.\w]+[+#]*|[^\w\s]", re.UNICODE)
METRIC = re.compile(
    r"(?<!\w)(?P<sign>[+\-\u2212])?\s*(?P<currency>[$???]|USD\s+|EUR\s+|GBP\s+|INR\s+)?"
    r"\s*(?P<value>\d+(?:,\d{3})*(?:\.\d+)?)"
    r"(?:\s*(?P<scale>thousand|million|billion|[kmb](?!\w)))?"
    r"(?:\s*(?P<unit>percentage points?|percent\b|%|milliseconds?|ms\b|seconds?|minutes?|hours?|"
    r"days?|weeks?|months?|years?|users?|requests?|customers?|kg\b|km\b))?", re.I
)
ACTION_EQUIVALENTS = {
    "developed": "built", "created": "built", "constructed": "built",
    "deployed": "deployed", "maintained": "maintained", "documented": "documented",
}
TAIL_CONNECTORS = {("by", "using"): ("using",), ("with", "the", "use", "of"): ("using",)}


def metrics(text):
    """A strict signature preserves signs, units, amounts and their order."""
    return tuple((
        (item["sign"] or "").replace("\u2212", "-"), (item["currency"] or "").strip().casefold(),
        item["value"].replace(",", ""), (item["scale"] or "").casefold(),
        (item["unit"] or "").casefold(),
    ) for item in METRIC.finditer(text))


def claim_tokens(text):
    tokens = TOKEN.findall(text)
    if tokens and tokens[0] in ACTION_EQUIVALENTS:
        tokens[0] = ACTION_EQUIVALENTS[tokens[0]]
    for index in range(1, len(tokens)):
        for phrase, equivalent in TAIL_CONNECTORS.items():
            if tuple(tokens[index:index + len(phrase)]) == phrase:
                tokens[index:index + len(phrase)] = equivalent
    return tokens


COLLABORATIVE_REDUCTION = re.compile(
    r"worked with (?P<team>.+?) to reduce (?P<outcome>.+?) by (?P<metric>\d+(?:\.\d+)?%) using (?P<tool>.+?)\.?$",
    re.I,
)


def canonical(text):
    return re.sub(r"\s+", " ", text.strip()).rstrip(".").casefold()


def approved_text(original, edit):
    if re.search(r"[\r\n\\{}<>]|\*\*", edit):
        return False
    text = canonical(original)
    candidate = canonical(edit)
    if candidate == text or metrics(text) != metrics(candidate):
        return False
    # Check an explicitly supported transformation with field order and ownership kept.
    collaborative = COLLABORATIVE_REDUCTION.fullmatch(text)
    if collaborative:
        group = collaborative.groupdict()
        if candidate == ("reduced {outcome} by {metric} with {team} using {tool}".format(**group)):
            return True
    return claim_tokens(text) == claim_tokens(candidate)


def verify_patch(patch: Patch, facts, allowed_ids):
    accepted, restored = {}, {}
    lookup = {fact.id: fact for fact in facts}
    counts = Counter(edit.id for edit in patch.bullets)
    for edit in patch.bullets:
        original = lookup.get(edit.id)
        if (counts[edit.id] != 1 or edit.id not in allowed_ids or original is None
                or original.kind != "bullet" or edit.parent_id != original.parent_id
                or edit.evidence_ids != [edit.id]):
            restored[edit.id] = "The proposal does not refer to one eligible source bullet."
            continue
        source_text = original.text_value or original.text
        if approved_text(source_text, edit.text):
            accepted[edit.id] = edit.text
        else:
            restored[edit.id] = "Wording, ownership, or outcome could not be verified."
    if patch.summary:
        summary = patch.summary
        source_ids = summary.evidence_ids
        items = [lookup.get(identifier) for identifier in source_ids]
        sentences = re.split(r"(?<=\.)\s+(?=[A-Z])", summary.text.strip())
        if (40 <= len(summary.text.split()) <= 75 and len(sentences) == len(items)
                and len(set(source_ids)) == len(source_ids)
                and all(fact is not None and fact.id in allowed_ids and fact.kind == "bullet"
                        and (canonical(fact.text_value or fact.text) == canonical(sentence)
                             or approved_text(fact.text_value or fact.text, sentence))
                        for fact, sentence in zip(items, sentences))):
            accepted["summary"] = summary.text
        else:
            restored["summary"] = "One or more summary claims could not be verified."

    return accepted, restored



def merge_verified(resume, facts, accepted):
    updated = deepcopy(resume)
    for fact in facts:
        if fact.id not in accepted or not fact.resume_path or fact.kind != "bullet":
            continue
        path = re.fullmatch(r"/(experience|projects)/(\d+)/descriptionPoints/(\d+)", fact.resume_path)
        if path:
            section, item, bullet = path.groups()
            updated[section][int(item)]["descriptionPoints"][int(bullet)] = accepted[fact.id]
    if "summary" in accepted:
        updated["summary"] = accepted["summary"]
    return updated
