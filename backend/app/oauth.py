"""Google OAuth (authorization-code flow with PKCE). One login grants identity AND read-only Gmail access."""
import os
from dataclasses import dataclass

from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2 import id_token
from google_auth_oauthlib.flow import Flow

from .config import Settings
from .demo.guard import forbid_in_demo

GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    GMAIL_SCOPE,
]


@dataclass
class OAuthResult:
    email: str
    email_verified: bool
    name: str | None
    refresh_token: str | None
    granted_scopes: set[str]
    picture: str | None = None  # Google profile photo URL, for the account chip


def _configure_transport(s: Settings) -> None:
    # oauthlib refuses http:// redirect URIs; allow it for local development only.
    if s.google_redirect_uri.startswith("http://localhost") or s.google_redirect_uri.startswith("http://127.0.0.1"):
        os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"
    # Google may return the scopes in a different order / normalised form.
    os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"


def _flow(s: Settings, state: str | None = None, code_verifier: str | None = None) -> Flow:
    if not (s.google_client_id and s.google_client_secret):
        raise RuntimeError("Google OAuth is not configured (GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET)")
    _configure_transport(s)
    config = {
        "web": {
            "client_id": s.google_client_id,
            "client_secret": s.google_client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [s.google_redirect_uri],
        }
    }
    return Flow.from_client_config(
        config,
        scopes=SCOPES,
        redirect_uri=s.google_redirect_uri,
        state=state,
        code_verifier=code_verifier,
        autogenerate_code_verifier=code_verifier is None,
    )


def start(s: Settings) -> tuple[str, str, str]:
    """Return (authorization_url, state, code_verifier)."""
    forbid_in_demo("Google sign-in")
    flow = _flow(s)
    url, state = flow.authorization_url(
        access_type="offline",  # issue a refresh token
        prompt="consent",  # ...every time, so Reconnect always yields a fresh one
        login_hint=s.allowed_email or None,
    )
    return url, state, flow.code_verifier


def exchange_code(s: Settings, code: str, state: str, code_verifier: str) -> OAuthResult:
    forbid_in_demo("Google sign-in")
    flow = _flow(s, state=state, code_verifier=code_verifier)
    flow.fetch_token(code=code)
    creds = flow.credentials
    claims = id_token.verify_oauth2_token(creds.id_token, GoogleRequest(), s.google_client_id)
    return OAuthResult(
        email=claims["email"],
        email_verified=bool(claims.get("email_verified")),
        name=claims.get("name"),
        picture=claims.get("picture"),
        refresh_token=creds.refresh_token,
        granted_scopes=set(creds.scopes or []),
    )
