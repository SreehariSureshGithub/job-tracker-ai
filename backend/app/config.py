"""Environment-driven settings. Loaded once; secrets never leave the backend.

Demo mode (DEMO_MODE=true in the process environment) is a separate, credential-free deployment: it never reads
backend/.env, and it refuses to start if any real credential is present. It is never a fallback: a real backend with
missing Supabase settings fails, it does not switch to demo data.
"""
import os
from functools import lru_cache
from urllib.parse import urlparse

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]", "::1"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    supabase_url: str = ""
    supabase_secret_key: str = ""

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_thinking_level: str = "minimal"  # blank = send no thinkingConfig
    gemini_rpm_limit: int = 8
    gemini_rpd_limit: int = 200

    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/auth/callback"
    allowed_email: str = ""
    session_secret: str = ""
    frontend_url: str = "http://localhost:3000"

    own_name: str = ""  # optional: your full name, always stripped from what is sent to Gemini

    ghosted_after_days: int = 21
    follow_up_after_days: int = 7

    # Dev-only bypass for steps 1-3 (OAuth arrives in step 4).
    auth_disabled: bool = False

    # Public demo: invented seed data in memory, no Supabase / Gmail / Google sign-in / Gemini / URL fetching.
    demo_mode: bool = False

    @model_validator(mode="after")
    def _auth_bypass_is_local_only(self) -> "Settings":
        if self.auth_disabled:
            host = urlparse(self.frontend_url).hostname or ""
            if host not in LOCAL_HOSTS:
                raise ValueError(
                    "AUTH_DISABLED=true is only allowed when FRONTEND_URL points at localhost"
                )
        return self

    @model_validator(mode="after")
    def _demo_holds_no_real_credentials(self) -> "Settings":
        if self.demo_mode:
            present = [name.upper() for name in FORBIDDEN_IN_DEMO if str(getattr(self, name) or "").strip()]
            if present:
                raise ValueError(
                    "DEMO_MODE=true refuses to start while real credentials are set: " + ", ".join(present)
                )
            if self.auth_disabled:
                raise ValueError("DEMO_MODE and AUTH_DISABLED cannot be combined")
        return self

    def require_supabase(self) -> None:
        missing = [
            name
            for name, val in (
                ("SUPABASE_URL", self.supabase_url),
                ("SUPABASE_SECRET_KEY", self.supabase_secret_key),
            )
            if not val
        ]
        if missing:
            raise RuntimeError(f"Missing required env vars: {', '.join(missing)} (see backend/.env.example)")


# Anything that could identify the owner or reach a real service. A demo process must have none of them.
FORBIDDEN_IN_DEMO = (
    "supabase_url",
    "supabase_secret_key",
    "gemini_api_key",
    "google_client_id",
    "google_client_secret",
    "allowed_email",
    "session_secret",
    "own_name",
)


def demo_requested() -> bool:
    return os.environ.get("DEMO_MODE", "").strip().lower() in {"1", "true", "yes", "on"}


@lru_cache
def get_settings() -> Settings:
    # A demo process never reads backend/.env (where the real credentials live); only its own environment.
    # If .env itself says DEMO_MODE=true while holding credentials, the validator above refuses to start.
    if demo_requested():
        return Settings(_env_file=None)
    return Settings()
