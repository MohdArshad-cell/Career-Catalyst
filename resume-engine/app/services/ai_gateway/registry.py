"""Only reviewed free-tier Gemini Developer API models may enter a route."""
from datetime import date, datetime, timezone
import json
import logging
import os
from dataclasses import dataclass, field
from hashlib import sha256
from functools import lru_cache

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .quota import Limits

PRIMARY = "gemini-3.1-flash-lite"
BACKUP = "gemini-3.5-flash-lite"
# Ordered from the lowest supported reasoning cost. Lite defaults to minimal.
LEVELS = {
    PRIMARY: ("minimal", "low", "medium", "high"),
    "gemini-helium": ("minimal", "low", "medium", "high", "xhigh"),
    BACKUP: ("minimal", "low", "medium", "high"),
    "gemini-3.8-flash": ("low", "medium", "high"),
    "gemini-3.6-flash": ("minimal", "low", "medium", "high"),
    "gemini-4-hydrogen": ("low", "medium", "high", "xhigh"),
}
SUPPORTED = tuple(LEVELS)
LITE = (PRIMARY, BACKUP)
RETIRE_31 = date(2027, 5, 1)
# Stable cache discriminator for the existing prompt/policy, independent of routing.
CACHE_FAMILY = os.getenv("TAILOR_MODEL", "gemini-3.5-flash-lite")
logger = logging.getLogger("uvicorn.error")


def alias(value: str) -> str:
    return sha256(value.encode()).hexdigest()[:24]


@dataclass(frozen=True)
class Credential:
    secret: str = field(repr=False)
    project: str
    identifier: str


def credentials(env):
    raw = env.get("GOOGLE_API_KEYS") or env.get("GOOGLE_API_KEY") or env.get("GEMINI_API_KEY", "")
    keys = [key.strip() for key in raw.split(",") if key.strip()]
    unique = list(dict.fromkeys(keys))
    labels = [x.strip() for x in (env.get("AI_PROJECT_IDS") or env.get("TAILOR_PROJECT_IDS", "")).split(",")]
    if len(keys) != len(unique):
        logger.warning("ai_config duplicate_credentials")
        if len(labels) == len(keys):
            paired = dict(zip(keys, labels))
            labels = ([paired[key] for key in unique]
                      if all(paired[key] == label for key, label in zip(keys, labels)) else [])
    if len(labels) != len(unique) or not all(labels):
        if unique:
            logger.warning("ai_config missing_or_invalid_mapping shared_quota")
        labels = [""] * len(unique)
    return tuple(Credential(key, alias("project:" + label) if label else "shared",
                            alias("credential:" + key)) for key, label in zip(unique, labels))


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Policy(Options):
    preferred: tuple[str, ...] = ()
    allowed_models: tuple[str, ...] = ()
    structured: bool = True
    streaming: bool = False
    output: int = Field(8192, ge=1, le=65536)
    attempts: int = Field(2, ge=1, le=2)
    timeout: float = Field(30, ge=1, le=35)
    fallback: bool = True
    limits: Limits | None = None


POLICIES = {
    "resume_tailor": Policy(output=16384), "ats_scanner": Policy(output=4096),
    "cover_letter": Policy(output=1600), "letter_editor": Policy(output=1400),
    "application_question": Policy(output=1200, timeout=18),
    "bullet_rewriter": Policy(output=1024, timeout=15),
    "resignation": Policy(output=1600), "outreach": Policy(output=4096),
    "interview": Policy(), "linkedin": Policy(), "roadmap": Policy(),
    "project_visualizer": Policy(), "text": Policy(structured=False),
}


class Model(Options):
    model_id: str
    priority: int = Field(ge=0)
    enabled: bool = True
    text: bool = True
    structured: bool = True
    # Capabilities can be restricted locally. This gateway uses unary calls only.
    streaming: bool = True
    max_input: int = Field(1048576, gt=0, le=1048576)
    max_output: int = Field(65536, gt=0, le=65536)
    timeout: float = Field(12, ge=1, le=30)
    allowed_services: tuple[str, ...] = ()
    projects: tuple[str, ...] = ()
    limits: Limits | None = None
    pool: str | None = Field(None, pattern=r"^[a-zA-Z0-9_-]{1,48}$")
    thinking_level: str | None = None
    temperature: float | None = Field(None, ge=0, le=2)


class Settings(Options):
    enabled: bool = True
    telemetry: bool = True
    health: bool = True
    fallback: bool = True
    attempts: int = Field(2, ge=1, le=2)
    deadline: float = Field(20, ge=1, le=35)
    threshold: int = Field(2, ge=1, le=100)
    initial: int = Field(60, ge=1, le=86400)
    maximum: int = Field(300, ge=1, le=86400)
    models: tuple[Model, ...]
    policies: dict[str, Policy]
    keys: tuple[Credential, ...] = Field(repr=False, exclude=True)
    limits: Limits
    user: Limits
    pools: dict[str, Limits]
    projects: dict[str, Limits]

    @model_validator(mode="after")
    def validate_configuration(self):
        ids = {m.model_id for m in self.models}
        if not self.keys or not any(m.enabled for m in self.models) or self.initial > self.maximum:
            raise ValueError("invalid configuration")
        if not ids <= set(SUPPORTED) or len(ids) != len(self.models):
            raise ValueError("invalid models")
        known = {k.project for k in self.keys}
        if not self.projects.keys() <= known:
            raise ValueError("unknown project")
        for model in self.models:
            if model.pool and model.pool not in self.pools:
                raise ValueError("unknown quota pool")
            if set(model.allowed_services) - self.policies.keys() or set(model.projects) - known:
                raise ValueError("unknown model scope")
        for p in self.policies.values():
            if p.streaming:
                raise ValueError("unsupported policy")
        return self


def configure(env):
    def data(name):
        result = json.loads(env.get("AI_" + name, "{}"))
        if not isinstance(result, dict):
            raise ValueError("expected object")
        return result

    if env.get("AI_ALLOW_PAID_MODELS", "false").lower() != "false":
        raise ValueError("paid models unavailable")
    primary = env.get("AI_PRIMARY_MODEL", PRIMARY).strip()
    names = [primary] + [x.strip() for x in env.get("AI_FALLBACK_MODELS", "").split(",") if x.strip()]
    options = data("MODEL_CONFIG")
    keys = credentials(env)
    known = {key.project for key in keys}
    pools = data("QUOTA_POOLS")
    models = []
    for i, name in enumerate(dict.fromkeys(names)):
        if name not in SUPPORTED:
            logger.warning("ai_config unsupported_model")
            continue
        try:
            entry = {"priority": i, "timeout": env.get("AI_REQUEST_TIMEOUT_SECONDS", 12), **options.get(name, {})}
            if "projects" in entry:
                labels = entry["projects"]
                if not isinstance(labels, list) or not labels or not all(isinstance(x, str) and x.strip() for x in labels):
                    raise ValueError("invalid scope")
                entry["projects"] = [alias("project:" + x.strip()) for x in labels]
            if name not in LITE:
                if not entry.get("projects"):
                    raise ValueError("project access unconfirmed")
                entry.setdefault("thinking_level", LEVELS[name][0])
            model = Model(model_id=name, **entry)
            if (model.thinking_level is not None and model.thinking_level not in LEVELS[name]
                    or model.temperature is not None and name not in LITE
                    or model.pool and model.pool not in pools
                    or set(model.allowed_services) - POLICIES.keys() or set(model.projects) - known):
                raise ValueError("unsupported options")
        except (ValueError, TypeError):
            logger.warning("ai_config model_disabled invalid_options_or_scope model=%s", name)
            continue
        models.append(model)
    # Retain explicit allowlists verbatim. Removing their last entry could
    # accidentally turn a restricted service into an unrestricted one.
    policies = POLICIES.copy()
    for service, fields in data("SERVICE_POLICIES").items():
        if service not in policies:
            raise ValueError("unknown service")
        policies[service] = Policy(**{**policies[service].model_dump(), **fields})
    # Independent application ceilings. Credentials never multiply these minute budgets.
    limits = Limits(int(env.get("AI_RPM", 5)), int(env.get("AI_INPUT_TPM", 60000)),
                    int(env.get("AI_RPD", 20)), **data("GLOBAL_BUDGET"))
    user = Limits(**{"rpm": min(5, limits.rpm), "input_tpm": limits.input_tpm,
                     "rpd": limits.rpd, **data("USER_LIMITS")})
    # Legacy Tailor settings can restrict Tailor only. An explicit service policy wins.
    legacy = ("TAILOR_RPM", "TAILOR_INPUT_TPM", "TAILOR_RPD")
    if not policies["resume_tailor"].limits and any(env.get(key) for key in legacy):
        cap = Limits(*(int(env.get(key) or default) for key, default in zip(legacy, limits.args())))
        policies["resume_tailor"] = policies["resume_tailor"].model_copy(update={"limits": cap})
    if not keys:
        logger.warning("ai_config missing_credentials")
    return Settings(
        models=models, policies=policies, keys=keys, limits=limits, user=user,
        pools=pools,
        projects={alias("project:" + k): v for k, v in data("PROJECT_LIMITS").items()},
        enabled=env.get("AI_GATEWAY_ENABLED", True), fallback=env.get("AI_FALLBACK_ENABLED", True),
        attempts=env.get("AI_MAX_ATTEMPTS", 2), deadline=env.get("AI_OVERALL_TIMEOUT_SECONDS", 20),
        health=env.get("AI_HEALTH_TRACKING_ENABLED", True), telemetry=env.get("AI_TELEMETRY_ENABLED", True),
        threshold=env.get("AI_FAILURE_THRESHOLD", 2), initial=env.get("AI_INITIAL_COOLDOWN_SECONDS", 60),
        maximum=env.get("AI_MAX_COOLDOWN_SECONDS", 300))


@lru_cache(maxsize=1)
def settings():
    try:
        cfg = configure(os.environ)
    except (TypeError, ValueError, AttributeError, KeyError, OverflowError, RecursionError):
        # Validation exceptions can contain input values. Local features stay available.
        logger.error("ai_config invalid remote_generation_disabled")
        cfg = None
    log_startup(cfg)
    return cfg


def excluded_by(model, policy, service, structured, size, output):
    if model.model_id == "gemini-3.1-flash-lite" and datetime.now(timezone.utc).date() >= RETIRE_31:
        return "retired"
    if not model.enabled:
        return "model_unavailable"
    if (policy.allowed_models and model.model_id not in policy.allowed_models or
            model.allowed_services and service not in model.allowed_services):
        return "service_restricted"
    if not model.text or (structured and not model.structured) or policy.streaming:
        return "schema_incompatible"
    if model.model_id in {"gemini-helium", "gemini-4-hydrogen"} and size + output > 1048576:
        return "input_limit"
    if size > model.max_input or output > model.max_output:
        return "input_limit" if size > model.max_input else "output_limit"
    return None


def routes(cfg, service, structured, size, output, hint=None, *, excluded=None):
    policy = cfg.policies[service]

    def rank(model):
        # Client hints and service preferences only order eligible backups.
        if model.model_id == cfg.models[0].model_id:
            return (0, 0)
        if model.model_id == hint:
            return (1, 0)
        if model.model_id in policy.preferred:
            return (2, policy.preferred.index(model.model_id))
        return (3, model.priority)

    eligible = []
    for model in cfg.models:
        reason = excluded_by(model, policy, service, structured, size, output)
        if not reason:
            eligible.append(model)
        elif excluded is not None:
            excluded[model.model_id] = reason
    return sorted(eligible, key=rank)


def fallback_block(cfg, policy, eligible, excluded):
    """Static routing restrictions only. Redis decides capacity immediately before sending."""
    if not cfg.fallback or not policy.fallback:
        return "fallback_disabled"
    if min(cfg.attempts, policy.attempts) < 2:
        return "attempt_limit_reached"
    if len(cfg.models) == 1:
        return "no_backup_configured"
    if len(eligible) < 2:
        return next(iter(excluded.values()), "model_unavailable")
    return None


def log_startup(cfg):
    if cfg is None:
        logger.warning('{"event":"ai_gateway_initialized","enabled":false,"reason":"invalid_configuration"}')
        return
    mapped = all(k.project != "shared" for k in cfg.keys)
    def ceilings(limits):
        if limits:
            return dict(rpm=limits.rpm, input_tpm=limits.input_tpm, rpd=limits.rpd)

    summary = dict(event="ai_gateway_initialized", application_limits=ceilings(cfg.limits),
                   user_limits=ceilings(cfg.user), tailor_limits=ceilings(cfg.policies["resume_tailor"].limits), enabled=cfg.enabled,
                   primary_model=cfg.models[0].model_id,
                   fallback_models=[m.model_id for m in cfg.models[1:]],
                   fallback_enabled=cfg.fallback, max_attempts=cfg.attempts,
                   configured_credentials=len(cfg.keys), project_mapping_valid=mapped,
                   quota_scopes=len({k.project for k in cfg.keys}), health_tracking=cfg.health,
                   overall_timeout_seconds=cfg.deadline, telemetry=cfg.telemetry)
    logger.info(json.dumps(summary, separators=(",", ":")))
    if not cfg.enabled:
        logger.warning("ai_config remote_generation_disabled")
    if len(cfg.models) == 1:
        logger.warning("ai_config no_backup_configured only_one_model")
    blocked = {}
    for service, policy in cfg.policies.items():
        excluded = {}
        models = routes(cfg, service, policy.structured, 0, policy.output, excluded=excluded)
        reason = fallback_block(cfg, policy, models, excluded)
        if not models:
            reason = "no_eligible_model"
        if reason:
            blocked.setdefault(reason, []).append(service)
    for reason, services in blocked.items():
        logger.warning("ai_config no_secondary_route reason=%s services=%s", reason, ",".join(services))


def configured_models(service):
    """Public registry metadata only. Health and quota are checked at dispatch."""
    cfg = settings()
    if not cfg or not cfg.enabled or service not in cfg.policies:
        return []
    policy = cfg.policies[service]
    return [model.model_id for model in routes(cfg, service, policy.structured, 0, policy.output)]
