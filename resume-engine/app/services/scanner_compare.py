"""Repeat only the local evidence checks against a fixed, account-bound rubric."""
import json

from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from pydantic import BaseModel, Field

from .ats_xray_service import quality
from .evaluate_service import assess
from .review_evidence import read_resume
from .review_results import VERSIONS, codec
from .scanner_match import passages
from .scanner_score import weighted_score
from .tailor.jobs import digest


class ComparisonRequest(BaseModel):
    ticket: str = Field(min_length=1, max_length=500_000)
    resume_text: str = Field(min_length=1, max_length=200_000)


def comparison_codec(owner):
    return codec(digest(["ats-comparison", VERSIONS["ai_evaluate"], owner]))


def attach_comparison(report, owner):
    value = report["score"] if report["score"] is not None else report.get("estimate")
    if value is None:
        return
    # No resume text or evidence quotes are needed to reapply the job criteria.
    fields = ("terms", "priority", "basis", "section", "status")
    quotes, rows = {}, []
    for item in report["requirements"]:
        if item["weight"]:
            rows.append([quotes.setdefault(item["jd_quote"], len(quotes)), *[item[k] for k in fields]])
    payload = dict(before=value, estimated=report["score"] is None, quotes=list(quotes), rows=rows,
                   dimensions=report["dimensions"])
    token = comparison_codec(owner).encrypt(json.dumps(payload, ensure_ascii=False).encode())
    if len(token) <= 500_000:
        report["comparison_ticket"] = token.decode()


def compare(request, owner):
    try:
        snapshot = json.loads(comparison_codec(owner).decrypt(request.ticket.encode(), ttl=3600))
    except InvalidToken:
        raise HTTPException(409, "This comparison expired or belongs to a different account. Open the scanner again.") from None
    evidence = read_resume(request.resume_text, project_context=True)
    normalized = passages(evidence.rows)
    items, changes = [], []
    for index, terms, priority, basis, section, before in snapshot["rows"]:
        item = dict(label=" or ".join(terms), terms=terms, priority=priority, basis=basis,
                    section=section, jd_quote=snapshot["quotes"][index], weight=1)
        status, _, reason = assess(item, evidence, normalized)
        items.append(dict(item, status=status))
        if before != status:
            changes.append(dict(label=item["label"], before=before, after=status, reason=reason))
    # Never inflate the after score by dropping a newly unreadable qualification.
    dimensions, after = weighted_score(items, evidence, quality(evidence))
    if any(r["status"] == "unclear" for r in items):
        after, dimensions = None, []
    return dict(before=snapshot["before"], after=after, estimated=snapshot["estimated"],
                original_dimensions=snapshot["dimensions"], dimensions=dimensions,
                changes=changes, count=len(items), charged_credits=0)
