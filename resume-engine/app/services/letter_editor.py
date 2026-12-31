"""Editor access and the existing sample path share the standard drafting flow."""
import os

from fastapi import HTTPException

from .cover_letter_service import generate_letter


def mode():
    value = os.getenv("COVER_LETTER_EDITOR_MODE", "preview").lower()
    return value if value in ("preview", "live") else "off"


def require_editor():
    if mode() == "off":
        raise HTTPException(503, "Letter editing is paused. The standard generator remains available.")


def compose(request, owner, sample=False):
    require_editor()
    return generate_letter(request, owner, sample=sample)
