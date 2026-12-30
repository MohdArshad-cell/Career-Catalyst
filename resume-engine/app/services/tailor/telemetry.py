"""Request-local provider and rendering measurements. Only numeric measurements and fixed labels leave here."""
import logging
import json
import re
from uuid import uuid4
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from time import perf_counter

active = ContextVar("tailor_metrics", default=None)
logger = logging.getLogger("uvicorn.error")


class Measurements:
    def __init__(self):
        self.values = Counter({key: 0 for key in (
            "logical_calls", "provider_attempts", "input_tokens", "output_tokens",
            "renders", "credit_delta",
        )})
        self.lock = Lock()
        self.fields = {}

    def add(self, name, value):
        with self.lock:
            self.values[name] += value


def count(name, value=1):
    current = active.get()
    if current is not None:
        current.add(name, value)


def label(key, value):
    """Only internally selected codes and numeric fields, never provider messages."""
    current = active.get()
    if current and isinstance(value, (int, bool, str)) and re.fullmatch(r"[A-Za-z0-9_.-]{1,72}", str(value)):
        with current.lock:
            current.fields[key] = value


def edit_decision(source_id, phrase, reason, *, recovered=False, accepted=False):
    """Bounded trace. Never include source, provider output or untrusted IDs."""
    current = active.get()
    if not current:
        return
    stage = "quality" if reason in {"unchanged", "unnecessary"} else "facts" if reason else "verified"
    category = {
        "missing_metrics": "measurement", "changed_numbers": "measurement",
        "missing_technology": "tool", "unsupported_technology": "tool",
        "ownership": "scope", "qualification": "credential", "unsafe_format": "format",
        "anchor": "source", "protected": "source",
    }.get(reason, "attribution" if stage == "facts" else "none")
    with current.lock:
        decisions = current.fields.setdefault("edit_decisions", [])
        if len(decisions) < 32:
            decisions.append(dict(id=source_id, kind="phrase" if phrase else "complete",
                                  stage=stage, category=category, reason=reason or "none",
                                  recovery="verified" if recovered else "failed" if stage == "facts"
                                  and category != "source" else "skipped", accepted=accepted))


@contextmanager
def baseline(operation):
    measurements = Measurements()
    measurements.fields["request_id"] = uuid4().hex
    token = active.set(measurements)
    if operation == "tailor":
        measurements.fields.update(cache="miss", credits_charged=0, summary_source="original", summary_rejection="none", ai_outcome="not_run",
                                   finish_reason="none", fallback="none", provider_status=0)
        measurements.values.update({k: 0 for k in ("accepted_edits", "eligible_bullets", "proposed_edits",
                                    "unchanged_edits", "summary_accepted", "provider_ms", "compile_ms",
                                    "verify_pdf_ms", "recovered_edits", "rejected_edits", "unsupported_edits", "partial_recovery")})
    started = perf_counter()
    status = "failed"
    try:
        yield measurements
        status = "success"
    finally:
        active.reset(token)
        logger.info("%s %s", "tailor_metrics" if operation == "tailor" else "service_metrics",
                    json.dumps(dict(operation=operation, status=status,
                                    duration_ms=round((perf_counter()-started)*1000),
                                    **measurements.fields, **measurements.values), separators=(",", ":")))


def timed(stage, function, *args, **kwargs):
    started = perf_counter()
    try:
        return function(*args, **kwargs)
    finally:
        count(stage + "_ms", round((perf_counter() - started) * 1000))
