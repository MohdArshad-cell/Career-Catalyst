"""Request-local provider and rendering measurements. Only numeric measurements and fixed labels leave here."""
import logging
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

    def add(self, name, value):
        with self.lock:
            self.values[name] += value


def count(name, value=1):
    current = active.get()
    if current is not None:
        current.add(name, value)


def on_request(request):
    if request.url.path.endswith(":generateContent"):
        count("provider_attempts")


@contextmanager
def baseline(operation):
    measurements = Measurements()
    token = active.set(measurements)
    started = perf_counter()
    status = "failed"
    try:
        yield measurements
        status = "success"
    finally:
        active.reset(token)
        logger.info("tailor_metrics operation=%s status=%s duration_ms=%d measurements=%s",
                    operation, status, (perf_counter() - started) * 1000, dict(measurements.values))


def timed(stage, function, *args, **kwargs):
    started = perf_counter()
    try:
        return function(*args, **kwargs)
    finally:
        count(stage + "_ms", round((perf_counter() - started) * 1000))
