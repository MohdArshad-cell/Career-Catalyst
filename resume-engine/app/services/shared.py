"""Shared local resources for business operations and AI admission."""
from functools import lru_cache
import re

import redis
from redis.backoff import NoBackoff
from redis.retry import Retry
from app.config import PROMPTS_DIR, REDIS_HOST, REDIS_PORT


@lru_cache(maxsize=1)
def get_redis_client():
    return redis.Redis(host=REDIS_HOST, port=REDIS_PORT, decode_responses=True,
                       socket_connect_timeout=2, socket_timeout=2, max_connections=48,
                       retry=Retry(NoBackoff(), 0))


# Generated documents are plain text. Keep markup and control characters out of exports.
UNSAFE_MARKUP = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]|\\[a-zA-Z]+|</?[a-zA-Z][^>]*>|javascript:", re.I)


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
