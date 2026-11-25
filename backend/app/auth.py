"""Auth dependency.

Step 1-3: only the local-dev bypass exists (AUTH_DISABLED=true, localhost only).
Step 4 replaces this with Google OAuth session checks restricted to ALLOWED_EMAIL.
"""
from fastapi import HTTPException, status

from .config import get_settings


def require_user() -> str:
    """Return the authenticated user's email, or raise 401."""
    s = get_settings()
    if s.auth_disabled:
        return "dev@localhost"
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
