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


@contextmanager
def baseline(operation):
    measurements = Measurements()
    measurements.fields["request_id"] = uuid4().hex
    token = active.set(measurements)
    if operation == "tailor":
        measurements.fields.update(cache="miss", credits_charged=0, ai_outcome="not_run",
                                   finish_reason="none", provider_status=0, merge_status="not_run",
                                   merge_error_code="none", generation_checkpoint_saved=False,
                                   generation_checkpoint_reused=False, quota_scope="none", retry_after_seconds=0,
                                   remaining_rpm=None, remaining_rpd=None)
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
