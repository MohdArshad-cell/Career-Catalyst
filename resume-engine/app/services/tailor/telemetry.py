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


def on_request(request):
    if request.url.path.endswith(":generateContent"):
        count("provider_attempts")


@contextmanager
def baseline(operation):
    measurements = Measurements()
    token = active.set(measurements)
    if operation == "tailor":
        measurements.fields.update(request_id=uuid4().hex, cache="miss", ai_outcome="not_run",
                                   finish_reason="none", fallback="none", provider_status=0)
        measurements.values.update({k: 0 for k in ("accepted_edits", "eligible_bullets", "proposed_edits",
                                    "unchanged_edits", "summary_accepted", "provider_ms", "compile_ms",
                                    "verify_pdf_ms", "partial_recovery")})
    started = perf_counter()
    status = "failed"
    try:
        yield measurements
        status = "success"
    finally:
        active.reset(token)
        if operation == "tailor":
            logger.info("tailor_metrics %s", json.dumps(dict(operation=operation, status=status,
                        duration_ms=round((perf_counter()-started)*1000), **measurements.fields,
                        **measurements.values), separators=(",", ":")))
        else:
            logger.info("tailor_metrics operation=%s status=%s duration_ms=%d measurements=%s",
                    operation, status, (perf_counter() - started) * 1000, dict(measurements.values))


def timed(stage, function, *args, **kwargs):
    started = perf_counter()
    try:
        return function(*args, **kwargs)
    finally:
        count(stage + "_ms", round((perf_counter() - started) * 1000))
