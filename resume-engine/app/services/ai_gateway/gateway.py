"""One logical generation with sequential, independently admitted Gemini attempts."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
from math import ceil
from time import monotonic
from typing import Callable, Generic, TypeVar
from uuid import uuid4

from fastapi import HTTPException
from redis.exceptions import RedisError

from app.services.shared import get_redis_client
from app.services.tailor import telemetry
from . import gemini, health
from .quota import ProviderBudget, pacific_day
from .registry import fallback_block, routes, settings, logger

T = TypeVar("T")


@dataclass
class AIResult(Generic[T]):
    service: str
    request_id: str
    data: T | None = field(default=None, repr=False)
    success: bool = False
    primary_model: str = ""
    model_used: str = ""
    attempts: int = 0
    provider_status: int = 0
    fallback_enabled: bool = False
    fallback_available: bool = False
    eligible_model_count: int = 0
    max_attempts: int = 0
    fallback_attempted: bool = False
    fallback_used: bool = False
    fallback_model: str | None = None
    fallback_reason: str | None = None
    fallback_skip_reason: str | None = None
    excluded_models: dict[str, str] = field(default_factory=dict)
    primary_failure: str = ""
    input_estimate: int = 0
    usage_reported: bool = False
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    latency_ms: int = 0
    finish_reason: str = ""
    error_category: str = ""
    retry_after_seconds: int = 0
    parsing: str = "not_run"
    quota_admitted: bool = False
    quota_scope: str = ""
    remaining_rpm: int | None = None
    remaining_rpd: int | None = None


class GatewayError(HTTPException):
    result: AIResult | None = None


class ProviderRejected(GatewayError):
    pass


class ProviderUnavailable(GatewayError):
    pass


class DailyRequestLimit(GatewayError):
    pass


class InvalidOutput(GatewayError):
    pass


def limited(reason, delay=0, scope=""):
    label = {"provider": "Gemini provider", "user": "Your account", "service": "Service",
             "application": "Application", "pool": "Shared model pool",
             "project": "Project", "model": "Model"}.get(scope, "AI")
    if reason in {"rpd", "daily_tokens", "spend", "daily"}:
        delay = max(delay, ceil(pacific_day(datetime.now(timezone.utc))[1] / 1000))
        return DailyRequestLimit(429, f"{label} daily limit reached. Retry in {ceil(delay/60)} minutes. No credits charged.",
                                 headers={"Retry-After": str(delay), "X-RateLimit-Window": "daily"})
    if reason in {"rpm", "tpm", "cooldown", "minute", "quota", "restriction"}:
        return GatewayError(429, f"{label} rate limit reached. Retry in {delay or 60} seconds. No credits charged.",
                            headers={"Retry-After": str(delay or 60)})
    return ProviderUnavailable(503, "AI generation is temporarily unavailable.",
                               headers={"Retry-After": str(delay or 60)})


def provider_error(failure):
    if failure.code == 429:
        return limited(failure.reason, failure.delay, "provider")
    if failure.code in {400, 401, 403, 404}:
        message = {"response_schema": "Gemini rejected the requested response format.",
                   "key_invalid": "Gemini authentication failed.",
                   "permission": "Gemini access was denied.",
                   "project_restricted": "Gemini project access is restricted.",
                   "model_unavailable": "The configured Gemini model is unavailable.",
                   "model_parameter": "Gemini rejected the model configuration.",
                   "token_limit": "The input exceeds the model limit."}
        return ProviderRejected(502, message.get(failure.reason, "Gemini rejected this request.") + " No credits charged.")
    status = 504 if failure.reason in {"timeout", "inflight_timeout", "deadline"} else 503
    return ProviderUnavailable(status, "Gemini is temporarily unavailable. Please try again later.",
                               headers={"Retry-After": str(failure.delay or 60)})


def publish(event, **fields):
    logger.info(json.dumps({"event": event, **fields}, separators=(",", ":")))


def reconcile(response, budget, ticket, result):
    usage = response.usage_metadata
    if not usage:
        return
    prompt, output, thoughts = (usage.prompt_token_count or 0, usage.candidates_token_count or 0,
                                usage.thoughts_token_count or 0)
    result.usage_reported = True
    result.input_tokens += prompt
    result.output_tokens += output
    result.thinking_tokens += thoughts
    try:
        budget.reconcile(ticket, prompt, 0, output_tokens=output if usage.candidates_token_count is not None else None,
                         thinking_tokens=thoughts)
    except RedisError:
        telemetry.count("usage_reconciliation_failed")


def parse(response, result, schema, parser):
    reason = response.candidates[0].finish_reason if response.candidates else None
    name = getattr(reason, "name", "UNKNOWN")
    result.finish_reason = name if name in gemini.types.FinishReason.__members__ else "UNKNOWN"
    if not response.candidates and getattr(getattr(response, "prompt_feedback", None), "block_reason", None):
        result.finish_reason = "BLOCKED"
    truncated = result.finish_reason == "MAX_TOKENS"
    if result.finish_reason != "STOP" and not (parser and truncated):
        result.parsing = "truncated" if truncated else "refused_or_empty"
        raise InvalidOutput(502, "Gemini could not finish the response. No credits charged.")
    try:
        text = response.text or ""
        if not text.strip():
            raise ValueError()
        if parser:
            value = parser(text, truncated)
        elif schema is not None:
            value = schema.model_validate_json(text)
        else:
            value = text
    except (ValueError, TypeError, AttributeError):
        result.parsing = "malformed"
        raise InvalidOutput(502, "Gemini returned an incomplete response. No credits charged.") from None
    result.parsing = "partial" if truncated else "valid"
    return value


def admission_block(reason):
    if reason in {"circuit", "probing", "degraded"}:
        return "model_unavailable"
    if reason == "cooldown":
        return "shared_cooldown"
    if reason == "access":
        return "no_authorized_capacity"
    if reason == "unavailable":
        return "redis_unavailable"
    return "quota_exhausted"


def reserve(redis, cfg, policy, result, model, owner, estimate, output, remaining, backup):
    pools = []
    if model.limits:
        pools.append(("model:" + model.model_id, model.limits))
    if model.pool:
        pools.append(("pool:" + model.pool, cfg.pools[model.pool]))
    if policy.limits:
        pools.append(("service:" + result.service, policy.limits))
    budget = ProviderBudget(redis, "tailor", cfg.limits, cfg.user, pools)
    circuit = budget.prefix + "health:" + model.model_id
    keys = [k for k in cfg.keys if not model.projects or k.project in model.projects]
    reason, ticket = budget.admit(
        owner, estimate, output_tokens=output, project_ids=[k.project for k in keys],
        health=circuit if cfg.health else None, caps=cfg.projects, remaining_ms=remaining, backup=backup,
        blocks=[health.blocks(budget.prefix, model.model_id, k) for k in keys])
    result.remaining_rpm = budget.remaining_rpm
    result.remaining_rpd = budget.remaining_rpd
    if not ticket:
        result.error_category = reason
        result.quota_scope = budget.scope
        telemetry.label("quota_scope", budget.scope or "route")
        telemetry.count("quota_" + reason)
        raise limited(reason, budget.delay, budget.scope)
    result.quota_scope = ""
    result.quota_admitted = True
    result.remaining_rpd = ticket.remaining
    return budget, circuit, ticket, keys[ticket.project_index]


def observe(cfg, budget, circuit, ticket, key, model, elapsed, failure):
    redis = budget.redis
    if failure:
        # Explicit Retry-After and quota restrictions are never bypassed via another key.
        if failure.code == 429 or (failure.delay and failure.transient):
            budget.suspend(failure.delay)
        elif failure.reason == "key_invalid":
            redis.set(health.blocks(budget.prefix, model, key)[0], "invalid", ex=max(600, failure.delay))
        elif failure.reason == "project_restricted":
            redis.set(health.blocks(budget.prefix, model, key)[2], failure.reason, ex=max(600, failure.delay))
        elif failure.code in {403, 404}:
            redis.set(health.blocks(budget.prefix, model, key)[1], failure.reason, ex=max(300, failure.delay))
    return health.record(redis, cfg, circuit, ticket, elapsed, failure)


def execute(cfg, result, redis, owner, contents, instructions, schema, parser, dispatch,
            output_limit, hint, until):
    policy = cfg.policies[result.service]
    result.fallback_enabled = cfg.fallback and policy.fallback
    result.max_attempts = min(cfg.attempts, policy.attempts) if result.fallback_enabled else 1
    try:
        # ATS uses JSON mode. Keep the full local model for validation in parse().
        wire = {} if result.service == "ats_scanner" else gemini.schema_for(schema) if schema else None
    except (ValueError, TypeError, RecursionError):
        result.error_category = "unsupported_schema"
        raise ProviderRejected(502, "Unsupported response format.") from None
    if policy.structured and not schema:
        result.error_category = "schema_required"
        raise ProviderRejected(502, "This operation requires structured output.")
    estimate = len(contents.encode()) + len(instructions.encode()) + len(json.dumps(wire)) + 64
    result.input_estimate = estimate
    output = min(output_limit or policy.output, policy.output)
    if estimate > cfg.limits.input_tpm or output < 1:
        result.error_category = "input_budget"
        raise GatewayError(413, "The request exceeds the AI budget. Shorten the input.")
    models = routes(cfg, result.service, bool(schema), estimate, output, hint,
                    excluded=result.excluded_models)
    result.eligible_model_count = len(models)
    block = fallback_block(cfg, policy, models, result.excluded_models)
    result.fallback_available = block is None
    if not models:
        result.error_category = "no_eligible_model"
        result.fallback_skip_reason = next(iter(result.excluded_models.values()), "model_unavailable")
        raise ProviderUnavailable(503, "No compatible AI model is configured for this tool. No credits charged.")
    result.primary_model = models[0].model_id
    if not result.fallback_enabled:
        models = models[:1]
    last = None
    for index, model in enumerate(models):
        remaining = int((until - monotonic()) * 1000)
        if index:
            result.fallback_model = model.model_id
        if remaining < 500:
            result.error_category = "deadline"
            raise ProviderUnavailable(504, "AI request timed out.")
        try:
            budget, circuit, ticket, key = reserve(redis, cfg, policy, result, model, owner,
                                                  estimate, output, remaining, index+1 < len(models))
        except GatewayError as exc:
            last = exc
            result.excluded_models[model.model_id] = result.error_category
            if not result.primary_failure:
                result.primary_failure = result.error_category
            if not index:
                result.fallback_reason = "primary_" + result.error_category
            result.fallback_skip_reason = admission_block(result.error_category)
            if not index and block and result.error_category not in {"unavailable", "cooldown"}:
                result.fallback_skip_reason = block
            if cfg.telemetry:
                publish("ai_gateway_skip", request_id=result.request_id, service=result.service,
                        model=model.model_id, reason=result.error_category, quota_scope=result.quota_scope,
                        quota_admitted=False,
                        retry_after_seconds=int((exc.headers or {}).get("Retry-After", 0)))
            if result.error_category in {"unavailable", "cooldown"} or result.quota_scope in {"application", "service", "user"}:
                raise
            continue
        # Refund only a definite pre-send rejection. Transport exceptions, in-flight
        # timeouts and every provider response must keep their reservations.
        unused = True
        try:
            if until <= monotonic():
                result.error_category = "deadline"
                raise ProviderUnavailable(504, "AI request timed out.")
            if not result.attempts and dispatch is not None and not dispatch():
                result.error_category = "duplicate"
                raise GatewayError(409, "This request is already in progress.")
            result.model_used = model.model_id
            result.fallback_skip_reason = None
            started = monotonic()
            unused = False
            response, failure, sent = gemini.send(key, model, contents, instructions, wire, output, until)
            unused = not sent and failure is not None and not failure.code and failure.reason != "inflight_timeout"
            sent = sent or response is not None or bool(failure and failure.code)
        finally:
            if unused:
                try:
                    budget.cancel(ticket, circuit)
                    result.quota_admitted = False
                    result.remaining_rpm += 1
                    result.remaining_rpd += 1
                    telemetry.count("reservation_released")
                except RedisError:
                    telemetry.count("reservation_release_failed")
        elapsed = round((monotonic() - started) * 1000)
        result.attempts += int(sent)
        result.fallback_attempted = index > 0 and sent
        telemetry.count("provider_ms", elapsed)
        code = failure.code if failure else 200
        result.provider_status = code
        result.error_category = failure.reason if failure else ""
        if code == 429:
            result.quota_scope = "provider"
            telemetry.label("quota_scope", "provider")
        telemetry.label("provider_status", code)
        telemetry.label("provider_reason", result.error_category or "ok")
        telemetry.label("model", model.model_id)
        if failure and not index:
            result.primary_failure = failure.reason
            result.fallback_reason = "primary_" + (str(code) if code else failure.reason)
        if not failure:
            reconcile(response, budget, ticket, result)
        try:
            cooldown = observe(cfg, budget, circuit, ticket, key, model.model_id, elapsed, failure)
        except RedisError:
            telemetry.count("health_update_failed")
            if failure:
                result.fallback_skip_reason = "redis_unavailable"
                raise provider_error(failure) from None
            cooldown = None
        if cfg.telemetry:
            publish("ai_gateway_attempt", request_id=result.request_id, service=result.service,
                    model=model.model_id,
                    attempt=result.attempts, sent=sent, provider_status=code,
                    reason=result.error_category or "ok", latency_ms=elapsed,
                    half_open=ticket.probe, cooldown_seconds=cooldown,
                    retry_after_seconds=failure.delay if failure else 0, remaining_rpm=result.remaining_rpm,
                    remaining_rpd=result.remaining_rpd)
        if not failure:
            result.data = parse(response, result, schema, parser)
            result.success = True
            result.fallback_used = result.fallback_attempted
            return result
        last = provider_error(failure)
        if failure.delay:
            result.fallback_skip_reason = "provider_retry_after"
        elif not sent or failure.reason == "inflight_timeout" or (failure.code == 0 and failure.reason == "timeout"):
            result.fallback_skip_reason = failure.reason
        elif not failure.transient and failure.reason != "model_unavailable":
            result.fallback_skip_reason = "non_retryable"
        elif block:
            result.fallback_skip_reason = block
        elif result.attempts >= result.max_attempts:
            result.fallback_skip_reason = "attempt_limit_reached"
        else:
            continue
        break
    raise last or limited("access")


def generate(*, service: str, payload: object, owner_id: str, instructions: str = "",
             response_schema: type[T] | None = None, dispatch: Callable[[], bool] | None = None,
             parser: Callable[[str, bool], T] | None = None, output_limit: int | None = None,
             redis=None, model_hint: str | None = None, deadline: float | None = None) -> AIResult[T]:
    started = monotonic()
    cfg = settings()
    current = telemetry.active.get()
    request_id = current.fields.get("request_id") if current else None
    result = AIResult(service if cfg and service in cfg.policies else "unknown", request_id or uuid4().hex)
    telemetry.count("logical_calls")
    lock = None
    try:
        if not cfg or not cfg.enabled or not owner_id or service not in cfg.policies:
            result.error_category = "configuration"
            raise ProviderUnavailable(503, "AI generation is disabled or misconfigured. No credits charged.")
        until = started + min(cfg.deadline, cfg.policies[service].timeout)
        if deadline is not None:
            until = min(deadline, until)
        contents = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        redis = redis if redis is not None else get_redis_client()
        # Tailor provides its own durable dispatch guard. Other calls use a transient lock.
        if dispatch is None:
            identity = json.dumps([owner_id, service, instructions, contents]).encode()
            guard = redis.lock("ai:flight:" + sha256(identity).hexdigest(), timeout=ceil(cfg.deadline)+10)
            if not guard.acquire(blocking=False):
                result.error_category = "duplicate"
                raise GatewayError(409, "This request is already in progress.")
            lock = guard
        return execute(cfg, result, redis, owner_id, contents, instructions, response_schema,
                       parser, dispatch, output_limit, model_hint, until)
    except RedisError:
        result.error_category = "redis_unavailable"
        failure = limited("unavailable")
        result.retry_after_seconds = 60
        failure.result = result
        raise failure from None
    except GatewayError as error:
        if isinstance(error, InvalidOutput):
            result.error_category = result.parsing
        result.retry_after_seconds = int((error.headers or {}).get("Retry-After", 0))
        error.result = result
        raise
    finally:
        if lock and result.fallback_skip_reason not in {"inflight_timeout", "timeout"}:
            try:
                lock.release()
            except RedisError:
                telemetry.count("lock_expiry")
        if result.fallback_attempted:
            result.fallback_skip_reason = None
        elif not result.success:
            if result.error_category == "deadline":
                result.fallback_skip_reason = "insufficient_deadline"
            elif result.error_category in {"unsupported_schema", "schema_required"}:
                result.fallback_skip_reason = "schema_incompatible"
            elif not result.fallback_skip_reason:
                result.fallback_skip_reason = result.error_category or "dispatch_aborted"
        result.latency_ms = round((monotonic() - started)*1000)
        telemetry.label("finish_reason", result.finish_reason or "none")
        telemetry.label("service", result.service)
        telemetry.label("primary_model", result.primary_model or "none")
        telemetry.label("fallback_reason", result.fallback_reason or "none")
        telemetry.label("fallback_used", result.fallback_used)
        telemetry.label("usage_reported", result.usage_reported)
        telemetry.count("input_estimate", result.input_estimate)
        for field_name in ("input_tokens", "output_tokens", "thinking_tokens"):
            telemetry.count(field_name, getattr(result, field_name))
        telemetry.count("provider_attempts", result.attempts)
        telemetry.label("remaining_rpm", result.remaining_rpm)
        telemetry.label("remaining_rpd", result.remaining_rpd)
        telemetry.label("retry_after_seconds", result.retry_after_seconds)
        if cfg and cfg.telemetry:
            publish("ai_gateway_result", **{k: v for k, v in vars(result).items() if k not in {"data", "attempts"}},
                    logical_calls=1, provider_attempts=result.attempts, cache_hit=False,
                    status="success" if result.success else "failed")
