"""
Centralized configuration for the Career Catalyst Resume Engine.
Single source of truth for all service settings.
"""
import os
from dotenv import load_dotenv

load_dotenv()

# ==========================================
# LLM CONFIGURATION
# ==========================================
LLM_MODEL = "gemini-4-hydrogen"
LLM_MODEL_LITE = "gemini-3.5-flash-lite"
LLM_THINKING_LEVEL = "low"  # Default thinking_level for Gemini 4 ("low", "medium", "high", "xhigh")
LLM_MAX_OUTPUT_TOKENS = 8192
LLM_MAX_OUTPUT_TOKENS_SMALL = 4096  # For smaller outputs (JD analysis, evaluation)
LLM_TEMPERATURE = 0.2
LLM_TEMPERATURE_STRICT = 0.0  # For strict data extraction (evaluation)
LLM_MAX_RETRIES = 5

# ==========================================
# API KEYS
# ==========================================
GOOGLE_API_KEYS_RAW = os.getenv("GOOGLE_API_KEYS", os.getenv("GOOGLE_API_KEY", ""))
GOOGLE_API_KEYS = [k.strip() for k in GOOGLE_API_KEYS_RAW.split(",") if k.strip()]

if not GOOGLE_API_KEYS:
    raise ValueError("CRITICAL: Neither GOOGLE_API_KEYS nor GOOGLE_API_KEY environment variables are set.")

# ==========================================
# REDIS CONFIGURATION
# ==========================================
REDIS_HOST = os.getenv("REDIS_HOST", "localhost")
REDIS_PORT = int(os.getenv("REDIS_PORT", 6379))
REDIS_KEY_LOCK_TTL = 60  # seconds to lock a rate-limited API key
REDIS_KEY_PREFIX = "gemini_lock:"

# ==========================================
# CACHING
# ==========================================
JD_CACHE_TTL = 86400  # 24 hours
TASK_EXPIRY = 3600  # 1 hour

# ==========================================
# PATHS
# ==========================================
from pathlib import Path
BASE_DIR = Path(__file__).resolve().parent.parent  # resume-engine/
APP_DIR = BASE_DIR / "app"
PROMPTS_DIR = APP_DIR / "prompts"
TEMPLATES_DIR = APP_DIR / "templates"

# Keep structured imports private until explicitly enabled for a deployment.
TAILOR_V2_ENABLED = os.getenv("TAILOR_V2_ENABLED", "false").strip().lower() == "true"

TAILOR_REMOTE_ALLOWED = os.getenv("TAILOR_REMOTE_ALLOWED", "false").strip().lower() == "true"
TAILOR_MODEL = os.getenv("TAILOR_MODEL", "gemini-3.5-flash-lite")
TAILOR_MAX_ATTEMPTS = 1
TAILOR_ATOMIC_CREDITS_ENABLED = os.getenv("TAILOR_ATOMIC_CREDITS_ENABLED", "false").strip().lower() == "true"
TAILOR_EXTENDED_IMPORTS_ENABLED = os.getenv("TAILOR_EXTENDED_IMPORTS_ENABLED", "false").strip().lower() == "true"
TAILOR_OCR_ENABLED = os.getenv("TAILOR_OCR_ENABLED", "false").strip().lower() == "true"
