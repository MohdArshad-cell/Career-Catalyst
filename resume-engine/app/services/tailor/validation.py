"""Conservative factual checks for bounded resume patches."""
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
import re

from .rewrite import Patch
from .requirements import TERM_PATTERNS
from .semantics import similarity

METRIC = re.compile(
    r"(?<!\w)(?P<sign>[+\-\u2212])?\s*(?P<currency>[$\u20b9\u20ac\u00a3]|USD\s+|EUR\s+|GBP\s+|INR\s+)?"
    r"\s*(?P<value>\d+(?:,\d{3})*(?:\.\d+)?)"
    r"(?:\s*(?P<scale>thousand|million|billion|[kmb](?!\w)))?"
    r"(?:\s*(?P<unit>percentage points?|percent\b|%|milliseconds?|ms\b|seconds?|minutes?|hours?|"
    r"days?|weeks?|months?|years?|users?|requests?|customers?|kg\b|km\b))?", re.I
)


def metrics(text):
    """A strict signature preserves signs, units, amounts and their order."""
    return tuple((
        (item["sign"] or "").replace("\u2212", "-"), (item["currency"] or "").strip().casefold(),
        item["value"].replace(",", ""), (item["scale"] or "").casefold(),
        (item["unit"] or "").casefold(),
    ) for item in METRIC.finditer(text))


ACTIONS = {
    "built": "built developed created constructed",
    "reduced": "reduced decreased cut lowered",
    "improved": "improved enhanced",
    "collaborated": "collaborated partnered",
    "supported": "supported assisted",
}
VERBS = {word: action for action, words in ACTIONS.items() for word in words.split()}
VERBS.update({word: word for word in (
    "designed implemented optimized documented tested maintained automated deployed delivered "
    "managed led coordinated increased saved integrated analyzed monitored reviewed migrated "
    "configured wrote launched evaluated trained resolved investigated published prepared "
    "develop build design maintain manage lead test support optimize reduce improve implement"
).split()})
VERBS["contributed"] = "contributed"
VERB = "(?:" + "|".join(VERBS) + ")"
BOUNDARY = re.compile(r"(?:;\s*|(?<=\.)\s+|,?\s+and\s+(?=" + VERB + r"\b))", re.I)
UNSAFE = re.compile(r"[\r\n\\{}<>]|\*\*|\[redacted\]", re.I)
RISK = re.compile(r"\b(?:led|managed|owned|directed|solely|independently|senior|chief|principal|"
                  r"never|not|no|without|helped|assisted|supported|team|together|jointly|"
                  r"caused|resulting|enabled|because|thereby|leading|drove|driving|production)\b", re.I)


def canonical(text):
    return " ".join(text.split()).rstrip(".").casefold()


def terminology(text):
    # Only reviewed, unambiguous aliases. Preserve punctuation in C++, C# and .NET.
    for name, patterns in TERM_PATTERNS.items():
        if len(patterns) > 1:
            for _, pattern in patterns[1:]:
                text = pattern.sub(name, text)
    return canonical(text)


@dataclass(frozen=True)
class Claim:
    action: str
    responsibility: str
    instruments: tuple
    collaborators: str
    outcomes: tuple
    period: str
    quantities: tuple


def claim(text):
    """Keep modifiers attached to their predicate. Never sort words or isolated numbers."""
    text = terminology(text)
    period = ""
    time = re.search(r"\s+((?:in|during|since|from) (?:q[1-4] )?\d{4}(?: to \d{4})?)$", text)
    if time:
        period, text = time[1], text[:time.start()]
    team = ""
    joint = re.match(r"(?:worked|collaborated|partnered) with (.+?) to (" + VERB + r")\b(.*)", text)
    if joint:
        action = {"reduce": "reduced", "build": "built", "develop": "built", "improve": "improved",
                  "maintain": "maintained", "design": "designed"}.get(joint[2], joint[2])
        team, text = joint[1], action + joint[3]
    text = re.sub(r"^i (?:successfully )?", "", text)
    text = re.sub(r"^successfully ", "", text)
    passive = re.fullmatch(r"(.+?) (?:was|were) (" + VERB + r") by me(.*)", text)
    if passive:
        text = passive[2] + " " + passive[1] + passive[3]
    front = re.match(r"^(?:using|with|via) ([^,]+), (.+)$", text)
    if front:
        text = front[2] + " using " + front[1]
    # Participation is distinct from delivering or owning the work.
    participation = re.match(r"^(?:worked on|contributed to) (.+)$", text)
    if participation:
        text = "contributed " + participation[1]
    verb, _, rest = text.partition(" ")
    if verb not in VERBS or not rest:
        return None
    # Separate causal clauses before interpreting tools or collaboration.
    body, *outcomes = re.split(r",? (resulting in|leading to|thereby|so that|which|enabling|reducing|increasing) ", rest)
    parts = re.split(r" (by using|using|with|via) ", body)
    if verb == "contributed":
        parts[0] = re.sub(r"^((?:rest )?apis|software|applications|services|websites) development$",
                          r"\1", parts[0])
    tools = []
    for connector, value in zip(parts[1::2], parts[2::2]):
        if not value:
            return None
        if connector == "with" and re.search(r"\b(team|engineers|colleagues|stakeholders|designers|partners)\b", value):
            if team:
                return None
            team = value
        else:
            # A human collaborator cannot be silently converted to an instrument.
            tools.append((connector if re.search(r"\b(team|engineers|colleagues|stakeholders|designers|partners)\b", value)
                          or verb in {"collaborated", "partnered", "integrated"} else "using", value))
    return Claim(VERBS[verb], parts[0], tuple(tools), team, tuple(outcomes), period, metrics(text))


def clauses(text):
    return [part.strip() for part in BOUNDARY.split(text.strip()) if part.strip()]


def proposed_claim(text):
    # A completed action can support a tool-purpose description. The reverse
    # direction could turn a goal into a delivered result.
    tool = re.fullmatch(r"used ([\w.+# -]{1,60}) to (automate|implement|test|design|develop|document|monitor|maintain) (.+)",
                        canonical(text))
    if tool:
        instrument, action, obj = tool.groups()
        past = action + ("d" if action.endswith("e") else "ed")
        return claim(f"{past} {obj} using {instrument}")
    return claim(text)


def verdict(sources, candidate):
    if UNSAFE.search(candidate) or not candidate.strip() or any(UNSAFE.search(s) for s in sources):
        return "rejected"
    originals = [part for source in sources for part in clauses(source)]
    proposed = clauses(candidate)
    if not proposed or len(originals) != len(proposed):
        return "rejected"
    # Reordering an entire independent predicate is safe only with its own bindings.
    if len(originals) > 32 or len(proposed) > 32:
        return "uncertain"
    if len(originals) > 1 and any(RISK.search(part) for part in originals):
        if len(sources) > 1:
            return "uncertain"
        if [claim(x) for x in proposed] != [claim(x) for x in originals]:
            return "uncertain"
    pool = [(part, claim(part)) for part in originals]
    for part in proposed:
        frame = proposed_claim(part)
        ranked = sorted(pool, key=lambda pair: similarity(pair[0], part), reverse=True)
        match = next((pair for pair in ranked if canonical(pair[0]) == canonical(part)
                      or (frame and pair[1] == frame)), None)
        if not match:
            if metrics(part):
                return "rejected"
            if any(metrics(source) == metrics(part)
                   and Counter(RISK.findall(canonical(source))) == Counter(RISK.findall(canonical(part)))
                   and similarity(source, part) >= .55 for source, _ in ranked):
                return "uncertain"
            return "rejected"
        pool.remove(match)
    return "verified"


def approved_text(original, edit):
    return canonical(original) != canonical(edit) and verdict([original], edit) == "verified"


def verify_patch(patch: Patch, facts, allowed_ids):
    accepted, restored = {}, {}
    lookup = {fact.id: fact for fact in facts if fact.kind == "bullet" and fact.id in allowed_ids}
    counts = Counter(edit.id for edit in patch.bullets)

    def sources(ids, parent=None):
        items = [lookup.get(key) for key in ids]
        if (len(set(ids)) != len(ids) or not all(item and item.parent_id and
                (not parent or item.parent_id == parent) for item in items)):
            return []
        return [item.text_value or item.text for item in items]

    def record(key, text, decision):
        if decision == "verified":
            accepted[key] = text
        elif decision == "uncertain":
            restored[key] = "Review required. The wording could not be verified. Original retained."
        else:
            restored[key] = "Rejected. Evidence, ownership or outcome changed. Original retained."

    for edit in patch.bullets:
        evidence = sources(edit.evidence_ids, edit.parent_id)
        if (counts[edit.id] != 1 or edit.id not in edit.evidence_ids or not evidence
                or canonical(edit.text) == canonical(evidence[edit.evidence_ids.index(edit.id)])):
            record(edit.id, edit.text, "rejected")
            continue
        record(edit.id, edit.text, verdict(evidence, edit.text))

    if patch.summary:
        summary = patch.summary
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", summary.text.strip())
        citations = summary.sentence_evidence or [[key] for key in summary.evidence_ids]
        status = "rejected"
        if (40 <= len(summary.text.split()) <= 75 and len(set(summary.evidence_ids)) == len(summary.evidence_ids) and not UNSAFE.search(summary.text)
                and len(sentences) == len(citations) and len(set(sentences)) == len(sentences)
                and Counter(summary.evidence_ids) == Counter(key for group in citations for key in group)
                and not re.search(r"(?i)\b(results-driven|highly motivated|passionate professional|"
                                  r"dynamic and dedicated|detail-oriented professional)\b", summary.text)):
            status = "verified"
            titles = {fact.resume_path.rsplit("/", 1)[0]: fact.text_value or fact.text
                      for fact in facts if fact.kind == "role" and fact.resume_path}
            for number, (sentence, ids) in enumerate(zip(sentences, citations)):
                evidence = sources(ids)
                if not evidence or len({lookup[key].parent_id for key in ids}) != 1:
                    status = "rejected"
                    break
                path = (lookup[ids[0]].resume_path or "").partition("/descriptionPoints/")[0]
                title = titles.get(path)
                if number == 0 and title and sentence.casefold().startswith(title.casefold() + " who "):
                    sentence = sentence[len(title) + 5:]
                status = verdict(evidence, sentence)
                if status != "verified":
                    break
        record("summary", summary.text, status)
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
