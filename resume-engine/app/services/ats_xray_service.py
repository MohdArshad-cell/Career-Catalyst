"""Resume-only quality observations. No provider, JD or credit dependency."""
from collections import Counter
import re

from .tailor.alignment import WEAK, clarify_result
from .tailor.text_profile import EMAIL
from .tailor.validation import TOOLS, edit_reason, metrics
from .review_evidence import read_resume

RESULT = re.compile(r"\b(?:improv\w*|reduc\w*|increas\w*|cut|prevent\w*|sav(?:ed|ing)|"
                    r"enabl\w*|eliminat\w*|streamlin\w*|grew|resolved|restored|stabilized|"
                    r"accelerat\w*|achiev\w*|avoid\w*|simplif\w*|raised|decreas\w*)\b", re.I)
NON_OUTCOME_NUMBER = re.compile(
    r"(?:\b(?:v(?:ersion)?|team of|group of|squad of)\s*\d+(?:\.\d+)*\b"
    r"|\b\d+[- ](?:person|member|developers?|engineers?|people|teammates?)\b"
    r"|\b(?:19|20)\d\d(?:[-/]\d{1,2}){0,2}\b)", re.I)
VERSION = re.compile(TOOLS.pattern + r"\s+v?\d+(?:\.\d+)*\b", re.I)


def quality(evidence):
    bullets = evidence.bullets
    counts = Counter(" ".join(row["text"].casefold().split()) for row in bullets)
    fixes, flags, missing, strengths = [], [], [], []
    impact = measured = concise = direct = 0
    seen = set()
    for row in bullets:
        line = row["text"]
        normalized = " ".join(line.casefold().split())
        weak, long = bool(WEAK.search(line)), len(line.split()) > 38
        outcome = bool(RESULT.search(line))
        numbers = metrics(NON_OUTCOME_NUMBER.sub("", VERSION.sub("", line)))
        # A version, date or team size alone is not an achievement.
        quantified = outcome and any(n[1] or n[4] or (n[6] and (n[7] or n[8])) for n in numbers)
        impact += outcome
        measured += quantified
        direct += not weak
        concise += not long
        if normalized in seen:
            continue
        seen.add(normalized)
        rewrite = clarify_result(line)
        if rewrite == line or edit_reason(line, rewrite):
            rewrite = ""
        if counts[normalized] > 1:
            note = "This wording repeats. Keep distinct responsibilities under each role."
        elif weak:
            note = "Lead with the action you performed. Keep the original level of responsibility."
        elif long:
            note = "Separate the action and outcome to make this long bullet easier to scan."
        elif len(line.split()) < 5 and not outcome:
            note = "Which task did you complete, and who benefited? Add only details you can confirm."
        else:
            continue
        fixes.append(dict(source_id=row["id"], context=row["context"], weak_point=line,
                          critique=note, rewrite_suggestion=rewrite))
    total = len(bullets)

    def percent(n):
        return round(100 * n / total) if total else None

    if not (evidence.sections & {"experience", "projects"}):
        missing.append("Work or projects were hard to identify. Consider a clear section heading.")
    if not evidence.contact.get("email") or not EMAIL.fullmatch(evidence.contact["email"]):
        flags.append("No readable contact email found. Check the extracted header.")
    if evidence.uncertain:
        flags.append("Some section boundaries are uncertain. Review the extracted text before relying on the report.")
    flags.extend(evidence.date_issues)
    if len(counts) < total:
        flags.append(f"{total - len(counts)} repeated bullet(s). Check for duplicate content.")
    if impact:
        strengths.append(f"{impact} of {total} bullets describe a possible outcome, including qualitative results.")
    if total and concise == total:
        strengths.append("All recognized bullets are within 38 words.")
    if "projects" in evidence.sections:
        strengths.append("Project evidence is available for review alongside employment.")
    # Expose the counts behind the score. Impact is descriptive, never a penalty for missing numbers.
    score = round(100 * (concise + direct + len(counts)) / (3 * total)) if total else None
    fixes.sort(key=lambda fix: (not fix["rewrite_suggestion"], -counts[" ".join(fix["weak_point"].casefold().split())]))
    return dict(overall_score=score, rubric="Writing v1", key_strengths=strengths,
                executive_summary=(f"{total} bullets reviewed. The writing score averages concision, "
                                   "direct openings and distinct wording." if total else
                                   "No clear bullets to score. Review the section headings and extraction."),
                missing_critical_sections=missing, red_flags=flags, suggestions=fixes[:3],
                counts=dict(bullets=total, concise=concise, direct=direct, distinct=len(counts),
                            impact=impact, quantified=measured),
                dimensions=dict(metrics=percent(measured), brevity=percent(concise), action_verbs=percent(direct)),
                sections=sorted(evidence.sections), impact_percentage=percent(impact))


def execute_ats_xray_chain(resume_text: str, model: str = None):
    return quality(read_resume(resume_text))
