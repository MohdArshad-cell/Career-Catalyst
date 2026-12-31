"""Unary Gemini Developer API transport. No SDK retry or automatic tool execution."""
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from functools import lru_cache
from math import ceil
import re
from threading import BoundedSemaphore
from time import monotonic

from google import genai
from google.genai import types
from google.genai.errors import APIError
import httpx

from .quota import pacific_day

BASE = "https://generativelanguage.googleapis.com"
_workers = ThreadPoolExecutor(max_workers=8, thread_name_prefix="gemini")
_slots = BoundedSemaphore(8)
_active = ContextVar("gemini_attempt", default=None)


@dataclass(frozen=True)
class Failure:
    code: int
    reason: str
    delay: int = 0

    @property
    def transient(self):
        return self.code in {408, 500, 502, 503, 504} or self.reason in {"timeout", "connection", "inflight_timeout"}


def retry_delay(error):
    headers = getattr(getattr(error, "response", None), "headers", {}) or {}
    delay = str(headers.get("retry-after", headers.get("Retry-After", ""))).strip()
    seconds = 0
    if delay.isdigit() and len(delay) <= 9:
        seconds = max(1, int(delay))
    elif delay:
        try:
            wait = (parsedate_to_datetime(delay) - datetime.now(timezone.utc)).total_seconds()
            seconds = max(1, ceil(wait))
        except (ValueError, TypeError, OverflowError):
            pass
    details = getattr(error, "details", None)
    if isinstance(details, dict):
        payload = details.get("error", details)
        items = payload.get("details") if isinstance(payload, dict) else None
        for item in items if isinstance(items, list) else []:
            value = str(item.get("retryDelay", "")) if isinstance(item, dict) else ""
            if re.fullmatch(r"\d{1,8}(?:\.\d+)?s", value):
                seconds = max(1, seconds, ceil(float(value[:-1])))
    return seconds


def classify(error):
    code = error.code if isinstance(error.code, int) else 0
    delay = retry_delay(error)
    message = str(getattr(error, "message", "")).lower()
    reason = {400: "invalid_request", 401: "key_invalid", 403: "permission", 404: "model_unavailable",
              408: "timeout", 429: "quota", 500: "internal", 502: "bad_gateway",
              503: "unavailable", 504: "timeout"}.get(code, "provider_error")
    if code == 400:
        for fragment, label in (("api key", "key_invalid"), ("schema", "response_schema"),
                                ("token", "token_limit"), ("model", "model_parameter"),
                                ("generation_config", "generation_config"),
                                ("generationconfig", "generation_config")):
            if fragment in message:
                reason = label
                break
    if code == 403 and any(term in message for term in ("project disabled", "billing", "service_disabled",
                                                        "api has not been used", "project is restricted")):
        reason = "project_restricted"
    if code == 429:
        details = (message + str(getattr(error, "details", ""))).lower()
        if re.search(r"per[ _-]?day|daily|\brpd\b", details):
            reason = "daily"
            delay = max(delay, ceil(pacific_day(datetime.now(timezone.utc))[1] / 1000))
        elif re.search(r"per[ _-]?minute|\b[rt]pm\b", details):
            reason = "minute"
        elif "billing" in details or "restricted" in details:
            reason = "restriction"
        delay = delay or 60
    return Failure(code, reason, delay)


@lru_cache(maxsize=64)
def schema_for(response_model):
    """Inline acyclic definitions. Enforce all original constraints again with Pydantic."""
    source = response_model.model_json_schema()
    definitions = source.get("$defs", {})

    def clean(node, stack=()):
        if "$ref" in node:
            name = node["$ref"].removeprefix("#/$defs/")
            if name in stack or name not in definitions:
                raise ValueError("unsupported schema reference")
            return clean(definitions[name], (*stack, name))
        if any(k in node for k in ("allOf", "oneOf", "patternProperties", "not")):
            raise ValueError("unsupported schema combination")
        result = {k: v for k, v in node.items() if k in {
            "type", "description", "enum", "required", "minimum", "maximum", "minItems", "maxItems"}}
        if "properties" in node:
            result["properties"] = {name: clean(value, stack) for name, value in node["properties"].items()}
        if "items" in node:
            result["items"] = clean(node["items"], stack)
        if "anyOf" in node:
            result["anyOf"] = [clean(value, stack) for value in node["anyOf"]]
        return result

    return clean(source)


@dataclass
class Attempt:
    deadline: float
    sent: bool = False


def before_send(request):
    attempt = _active.get()
    if not attempt or attempt.sent or monotonic() >= attempt.deadline or (
            request.url.host != "generativelanguage.googleapis.com" or request.url.scheme != "https"
            or not request.url.path.endswith(":generateContent")):
        raise RuntimeError("Unexpected provider dispatch")
    attempt.sent = True


@lru_cache(maxsize=12)
def client(secret):
    return genai.Client(api_key=secret, vertexai=False, http_options=types.HttpOptions(
        base_url=BASE, api_version="v1beta", retry_options=types.HttpRetryOptions(attempts=1),
        client_args={"event_hooks": {"request": [before_send]}, "follow_redirects": False,
                     "limits": httpx.Limits(max_connections=8, max_keepalive_connections=2)}))


def _invoke(attempt, credential, model, config, contents):
    token = _active.set(attempt)
    try:
        return client(credential.secret).models.generate_content(
            model=model.model_id, contents=contents, config=config), None
    except APIError as error:
        return None, classify(error)
    except (TimeoutError, httpx.TimeoutException):
        return None, Failure(0, "timeout")
    except httpx.TransportError:
        return None, Failure(0, "connection")
    except Exception:
        # SDK validation and response errors may embed the payload or request headers.
        return None, Failure(0, "sdk_error")
    finally:
        _active.reset(token)


def send(credential, model, contents, instructions, schema, output, deadline):
    """A wall deadline also bounds slow reads. Never race fallback against a running request."""
    deadline = min(deadline, monotonic() + model.timeout)
    remaining = deadline - monotonic()
    if remaining <= 0 or not _slots.acquire(blocking=False):
        return None, Failure(0, "capacity"), False
    attempt = Attempt(deadline)
    try:
        config = types.GenerateContentConfig(
            system_instruction=instructions or None, temperature=model.temperature,
            thinking_config=(types.ThinkingConfig(thinking_level=model.thinking_level.upper())
                             if model.thinking_level else None),
            response_mime_type="application/json" if schema is not None else None,
            response_json_schema=schema or None, max_output_tokens=output,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            http_options=types.HttpOptions(timeout=max(1, int(remaining*1000)),
                                           retry_options=types.HttpRetryOptions(attempts=1)))
        future = _workers.submit(_invoke, attempt, credential, model, config, contents)
    except Exception:
        _slots.release()
        return None, Failure(0, "sdk_config"), False
    future.add_done_callback(lambda _: _slots.release())
    try:
        response, failure = future.result(timeout=max(0, deadline - monotonic()))
    except TimeoutError:
        return None, Failure(0, "inflight_timeout"), attempt.sent
    return response, failure, attempt.sent
