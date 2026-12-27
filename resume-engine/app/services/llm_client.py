"""
Unified LLM Client for Career Catalyst.
Replaces 3 separate call_gemini_api() / key rotation / JSON parsing implementations
with a single, battle-tested module used by all services.
"""
import json
import re
import time
from functools import lru_cache
from pathlib import Path

import httpx
import redis
from app.services.tailor import telemetry
from google import genai
from google.genai import types

from app.config import (
    GOOGLE_API_KEYS, LLM_MODEL, LLM_MODEL_LITE, LLM_THINKING_LEVEL,
    LLM_MAX_OUTPUT_TOKENS, LLM_TEMPERATURE, LLM_MAX_RETRIES,
    REDIS_HOST, REDIS_PORT, REDIS_KEY_LOCK_TTL, REDIS_KEY_PREFIX,
    PROMPTS_DIR,
)

# Map retired/shutdown model IDs (e.g. from cached frontend clients) to active GA models
DEPRECATED_MODEL_ALIASES = {
    "gemini-3.1-flash-lite-preview": LLM_MODEL,
    "gemini-3.1-flash-lite": "gemini-3.1-flash-lite",
}


# ==========================================
# 1. REDIS-BACKED API KEY ROTATION
# ==========================================
_redis_client = None

def _get_redis():
    """Lazy Redis connection — won't crash if Redis is down."""
    global _redis_client
    if _redis_client is None:
        try:
            _redis_client = redis.Redis(
                host=REDIS_HOST,
                port=REDIS_PORT,
                decode_responses=True,
                socket_connect_timeout=2,
            )
            _redis_client.ping()
        except Exception as e:
            print(f"⚠️ Redis unavailable ({e}). Falling back to round-robin key rotation.")
            _redis_client = False  # Sentinel: attempted but failed
    return _redis_client if _redis_client else None


# Simple round-robin fallback counter
_round_robin_idx = 0


def get_api_key() -> str:
    """Get the next available (non-rate-limited) API key in round-robin fashion."""
    global _round_robin_idx
    
    r = _get_redis()
    if r:
        # Redis-backed: check keys in round-robin order
        for _ in range(len(GOOGLE_API_KEYS)):
            key = GOOGLE_API_KEYS[_round_robin_idx % len(GOOGLE_API_KEYS)]
            _round_robin_idx += 1
            if not r.exists(f"{REDIS_KEY_PREFIX}{key}"):
                return key
        
        # All keys locked — wait with backoff
        print("⚠️ All API keys rate-limited/locked. Using fallback with short backoff.")
        time.sleep(0.5)
        key = GOOGLE_API_KEYS[_round_robin_idx % len(GOOGLE_API_KEYS)]
        _round_robin_idx += 1
        return key
    else:
        # Round-robin fallback (no Redis)
        key = GOOGLE_API_KEYS[_round_robin_idx % len(GOOGLE_API_KEYS)]
        _round_robin_idx += 1
        return key


def lock_api_key(key: str):
    """Mark a key as rate-limited in Redis for REDIS_KEY_LOCK_TTL seconds."""
    r = _get_redis()
    if r:
        try:
            r.setex(f"{REDIS_KEY_PREFIX}{key}", REDIS_KEY_LOCK_TTL, "locked")
        except Exception:
            pass  # Non-critical — next call will just retry the key


def get_redis_client():
    """Expose Redis client for services that need direct cache access (e.g., JD caching)."""
    return _get_redis()


# ==========================================
# 2. GEMINI API — SINGLE IMPLEMENTATION
# ==========================================
# Cache client instances per API key to avoid re-initialization
_client_cache: dict = {}


def _get_client(api_key: str, api_version: str = None) -> genai.Client:
    """Get or create a cached Client for the given API key and API version."""
    cache_key = (api_key, api_version)
    if cache_key not in _client_cache:
        options = {"client_args": {"event_hooks": {"request": [telemetry.on_request]}}}
        if api_version:
            _client_cache[cache_key] = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(api_version=api_version, **options),
            )
        else:
            _client_cache[cache_key] = genai.Client(api_key=api_key, http_options=types.HttpOptions(**options))
    return _client_cache[cache_key]


def _resolve_model(model: str = None) -> str:
    """Resolve model name, translating retired aliases to active GA defaults."""
    chosen = (model or LLM_MODEL).strip()
    return DEPRECATED_MODEL_ALIASES.get(chosen, chosen)


def _build_gen_config(
    base_kwargs: dict,
    model_name: str,
    thinking_level: str = None,
) -> types.GenerateContentConfig:
    """Build GenerateContentConfig tailored to the target model family."""
    kwargs = dict(base_kwargs)
    if model_name.startswith("gemini-4"):
        # Gemini 4 ignores custom temperature and defaults thinking_level to "high"
        kwargs.pop("temperature", None)
        level = (thinking_level or LLM_THINKING_LEVEL).lower()
        if level in ("low", "medium", "high", "xhigh") and hasattr(types, "ThinkingConfig"):
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_level=level)
    return types.GenerateContentConfig(**kwargs)


class ProviderUnavailable(RuntimeError):
    """A bounded request failed before a billable result was produced."""

    def __init__(self, status):
        self.status = status
        super().__init__("AI provider unavailable")


def _generate_with_retry(
    prompt: str,
    base_config_kwargs: dict,
    *,
    model: str = None,
    thinking_level: str = None,
    max_retries: int = None,
    label: str = "Gemini",
    timeout_ms: int = None,
) -> str:
    """Shared Gemini call with key rotation, v1beta routing for previews, and 404 model fallback."""
    telemetry.count("logical_calls")
    _max_retries = max_retries or LLM_MAX_RETRIES
    if timeout_ms is not None:
        # Bound both SDK transport retries and this wrapper for interactive calls.
        _max_retries = 1
        base_config_kwargs = {**base_config_kwargs, "http_options": types.HttpOptions(
            timeout=timeout_ms, retry_options=types.HttpRetryOptions(attempts=1))}
    _model = _resolve_model(model)

    for attempt in range(_max_retries):
        api_key = get_api_key()
        api_version = "v1beta" if "preview" in _model.lower() else None
        client = _get_client(api_key, api_version)
        gen_config = _build_gen_config(base_config_kwargs, _model, thinking_level)

        try:
            response = client.models.generate_content(
                model=_model,
                contents=prompt,
                config=gen_config,
            )
            usage = getattr(response, "usage_metadata", None)
            telemetry.count("input_tokens", getattr(usage, "prompt_token_count", 0) or 0)
            telemetry.count("output_tokens", getattr(usage, "candidates_token_count", 0) or 0)
            return response.text
        except Exception as e:
            if timeout_ms is not None:
                code = getattr(e, "code", None)
                status = 504 if isinstance(e, (TimeoutError, httpx.TimeoutException)) or code in (408, 504) else (
                    429 if code == 429 else 503)
                print(f"Tailor provider failure: status={code if isinstance(code, int) else 'unknown'} "
                      f"type={type(e).__name__} timeout_ms={timeout_ms}", flush=True)
                raise ProviderUnavailable(status) from e
            error_msg = str(e).lower()
            if any(err in error_msg for err in ["429", "quota", "403", "permission_denied"]):
                print(f"⚠️ Key rejected or rate limited (attempt {attempt + 1}/{_max_retries}). Locking key & rotating...")
                lock_api_key(api_key)
                backoff = min(0.5 * (2 ** attempt), 8)
                time.sleep(backoff)
                continue

            if "404" in error_msg or "not_found" in error_msg:
                if _model != LLM_MODEL:
                    print(f"⚠️ Model '{_model}' returned 404. Falling back to '{LLM_MODEL}'...")
                    _model = LLM_MODEL
                    continue
                if _model != LLM_MODEL_LITE:
                    print(f"⚠️ Model '{_model}' returned 404. Falling back to '{LLM_MODEL_LITE}'...")
                    _model = LLM_MODEL_LITE
                    continue
                raise RuntimeError(f"{label} model '{_model}' not found: {str(e)}") from e

            print(f"❌ {label} API Error (attempt {attempt + 1}): {type(e).__name__}")
            if attempt == _max_retries - 1:
                raise RuntimeError(
                    f"{label} failed permanently after {_max_retries} attempts: {str(e)}"
                ) from e
            time.sleep(min(1.0 * (2 ** attempt), 8))

    raise RuntimeError(f"API Rate Limit: All {_max_retries} attempts exhausted.")


def call_llm(
    prompt: str,
    *,
    schema=None,
    timeout_ms: int = None,
    force_json: bool = True,
    temperature: float = None,
    max_output_tokens: int = None,
    max_retries: int = None,
    model: str = None,
    thinking_level: str = None,
) -> str:
    """
    Call the Gemini API with automatic key rotation, retry, and rate-limit handling.
    
    Args:
        prompt: The prompt text.
        schema: Optional Pydantic model — its JSON schema will be appended to the prompt.
        force_json: If True, request JSON response mime type.
        temperature: Override default temperature.
        max_output_tokens: Override default max tokens.
        max_retries: Override default retry count.
        model: Override default LLM model.
        thinking_level: Override default Gemini 4 thinking_level ("low", "medium", "high", "xhigh").
    
    Returns:
        Raw response text from the LLM.
    """
    _temperature = temperature if temperature is not None else LLM_TEMPERATURE
    _max_tokens = max_output_tokens or LLM_MAX_OUTPUT_TOKENS

    config_kwargs = {
        "max_output_tokens": _max_tokens,
        "temperature": _temperature,
    }
    if force_json:
        config_kwargs["response_mime_type"] = "application/json"

    if schema:
        schema_json = json.dumps(schema.model_json_schema(), indent=2)
        prompt = (
            prompt
            + "\n\nCRITICAL INSTRUCTION: You MUST return a raw, highly structured JSON object "
            "that exactly matches this OpenAPI schema. Do NOT wrap it in markdown backticks:\n"
            + schema_json
        )

    return _generate_with_retry(
        prompt,
        config_kwargs,
        model=model,
        thinking_level=thinking_level,
        max_retries=max_retries,
        label="Gemini",
        timeout_ms=timeout_ms,
    )


def call_llm_structured(
    prompt: str,
    *,
    response_schema=None,
    temperature: float = 0.0,
    max_output_tokens: int = None,
    max_retries: int = None,
    model: str = None,
    thinking_level: str = None,
) -> dict:
    """
    Call the Gemini API with native structured output (response_schema).
    Returns parsed dict directly. Used by evaluate_service.
    """
    config_kwargs = {
        "temperature": temperature,
        "response_mime_type": "application/json",
    }
    if response_schema:
        config_kwargs["response_schema"] = response_schema

    raw_text = _generate_with_retry(
        prompt,
        config_kwargs,
        model=model,
        thinking_level=thinking_level,
        max_retries=max_retries,
        label="Structured",
    )
    return json.loads(raw_text)


# ==========================================
# 3. JSON PARSING UTILITY
# ==========================================
def parse_ai_json(raw_text: str) -> dict:
    """
    Parse AI-generated JSON, handling markdown code fences and other quirks.
    Replaces extract_and_parse_ai_json() from tailor_service.
    """
    # Try direct parse first (fastest path)
    try:
        return json.loads(raw_text)
    except json.JSONDecodeError:
        pass

    # Strip markdown code fences: ```json ... ``` or ``` ... ```
    tick = chr(96)
    pattern = r'' + tick * 3 + r'(?:json)?\n?'
    clean_text = re.sub(pattern, '', raw_text).replace(tick * 3, '').strip()
    try:
        return json.loads(clean_text)
    except json.JSONDecodeError as e:
        print(f"❌ FATAL JSON ERROR. Raw Output:\n{raw_text[:500]}")
        raise RuntimeError("CRITICAL: AI returned malformed JSON.") from e


# ==========================================
# 4. PROMPT FILE LOADER WITH CACHING
# ==========================================
@lru_cache(maxsize=32)
def load_prompt(service_name: str, filename: str) -> str:
    """
    Load a prompt file from app/prompts/{service_name}/{filename}.
    Results are cached in memory after first read.
    """
    file_path = PROMPTS_DIR / service_name / filename
    if not file_path.exists():
        raise FileNotFoundError(f"Missing prompt file at: {file_path}")
    with open(file_path, 'r', encoding='utf-8') as f:
        return f.read()
