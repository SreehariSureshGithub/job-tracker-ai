"""Authentication dependency: a signed session cookie whose email equals ALLOWED_EMAIL.

AUTH_DISABLED=true is a localhost-only development bypass (enforced in config.Settings).
"""
from fastapi import HTTPException, Request, status

from .config import get_settings


def is_allowed(email: str | None) -> bool:
    allowed = get_settings().allowed_email.strip().lower()
    return bool(email) and bool(allowed) and email.strip().lower() == allowed


def require_user(request: Request) -> str:
    """Return the authenticated user's email, or raise 401."""
    if get_settings().auth_disabled:
        return "dev@localhost"
    email = request.session.get("email")
    if is_allowed(email):
        return email
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
