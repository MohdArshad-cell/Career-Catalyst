"""
Centralized configuration for the Career Catalyst Resume Engine.
Single source of truth for all service settings.
"""
import os
from dotenv import load_dotenv

load_dotenv()

# ==========================================
# REDIS CONFIGURATION
# ==========================================
REDIS_HOST = os.getenv("REDIS_HOST", "localhost")
REDIS_PORT = int(os.getenv("REDIS_PORT", 6379))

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

TAILOR_REMOTE_ALLOWED = os.getenv("TAILOR_REMOTE_ALLOWED", "false").strip().lower() == "true"
TAILOR_ATOMIC_CREDITS_ENABLED = os.getenv("TAILOR_ATOMIC_CREDITS_ENABLED", "false").strip().lower() == "true"
