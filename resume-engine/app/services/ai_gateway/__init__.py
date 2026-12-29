"""Shared gateway API. Services own prompts, validation and billing."""
from .gateway import (AIResult, DailyRequestLimit, GatewayError, InvalidOutput,
                      ProviderRejected, ProviderUnavailable, generate)
from .registry import CACHE_FAMILY, settings

__all__ = ["generate", "AIResult", "GatewayError", "DailyRequestLimit", "InvalidOutput",
           "ProviderRejected", "ProviderUnavailable", "CACHE_FAMILY", "settings"]
