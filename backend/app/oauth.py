"""Google OAuth (authorization-code flow with PKCE), in separate steps: signing in asks who you are, connecting Gmail asks
for read-only access to it, and connecting the address that sends the invitations (owner only) asks to send mail and nothing
else. All come back to the one registered callback address."""
import os
import secrets
from dataclasses import dataclass

import requests
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2 import id_token
from google_auth_oauthlib.flow import Flow

from . import logs
from .config import Settings
from .demo.guard import forbid_in_demo

GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
SIGN_IN_SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
]
CONNECT_SCOPES = [*SIGN_IN_SCOPES, GMAIL_SCOPE]
SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
SEND_SCOPES = ["openid", "https://www.googleapis.com/auth/userinfo.email", SEND_SCOPE]
SEND_STATE = "send."  # how the state of a sending flow begins: sign_ins has no purpose of its own for it
REVOKE_URI = "https://oauth2.googleapis.com/revoke"
_ALREADY_REVOKED = ("invalid_token", "invalid_grant")


@dataclass
class OAuthResult:
    email: str
    email_verified: bool
    name: str | None
    refresh_token: str | None
    granted_scopes: set[str]
    picture: str | None = None  # Google profile photo URL, for the account chip
    access_token: str | None = None  # to withdraw the permission of a wrong account that gave no refresh token
    google_id: str | None = None  # the account's permanent id (the `sub` claim)


def _configure_transport(s: Settings) -> None:
    # oauthlib refuses http:// redirect URIs; allow it for local development only.
    if s.google_redirect_uri.startswith("http://localhost") or s.google_redirect_uri.startswith("http://127.0.0.1"):
        os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"
    # Google may return the scopes in a different order / normalised form.
    os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"


def _flow(s: Settings, scopes: list[str], state: str | None = None, code_verifier: str | None = None) -> Flow:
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
        scopes=scopes,
        redirect_uri=s.google_redirect_uri,
        state=state,
        code_verifier=code_verifier,
        autogenerate_code_verifier=code_verifier is None,
    )


def start(s: Settings) -> tuple[str, str, str]:
    """Sign in. Return (authorization_url, state, code_verifier)."""
    forbid_in_demo("Google sign-in")
    flow = _flow(s, SIGN_IN_SCOPES)
    url, state = flow.authorization_url(
        access_type="online",  # no refresh token (the library asks for one unless told not to)
        prompt="select_account",  # no login_hint: it would show an address to whoever opens this page
    )
    return url, state, flow.code_verifier


def start_connect(s: Settings) -> tuple[str, str, str]:
    """Connect Gmail: the account chooser, then the permission screen. Return (authorization_url, state, code_verifier)."""
    forbid_in_demo("Google sign-in")
    flow = _flow(s, CONNECT_SCOPES)
    url, state = flow.authorization_url(
        access_type="offline",  # issue a refresh token
        prompt="select_account consent",  # ...every time, so connecting always yields a fresh one
    )
    return url, state, flow.code_verifier


def start_sending(s: Settings) -> tuple[str, str, str]:
    """Connect the sending address: any Google account. Return (authorization_url, state, code_verifier)."""
    forbid_in_demo("Google sign-in")
    flow = _flow(s, SEND_SCOPES)
    url, state = flow.authorization_url(
        access_type="offline",
        prompt="select_account consent",
        state=SEND_STATE + secrets.token_urlsafe(32),
    )
    return url, state, flow.code_verifier


def _granted(creds) -> set[str]:
    """What Google granted, which may be less than what was asked for (`creds.scopes`). RFC 6749: an answer that names no
    scopes granted the ones asked for."""
    value = creds.granted_scopes or creds.scopes or []
    return set(value.split() if isinstance(value, str) else value)


def exchange_code(
    s: Settings, code: str, state: str, code_verifier: str, scopes: list[str] = CONNECT_SCOPES
) -> OAuthResult:
    """`scopes`: what this flow asked for."""
    forbid_in_demo("Google sign-in")
    flow = _flow(s, scopes, state=state, code_verifier=code_verifier)
    flow.fetch_token(code=code)
    creds = flow.credentials
    claims = id_token.verify_oauth2_token(creds.id_token, GoogleRequest(), s.google_client_id)
    return OAuthResult(
        email=claims["email"],
        email_verified=bool(claims.get("email_verified")),
        name=claims.get("name"),
        picture=claims.get("picture"),
        refresh_token=creds.refresh_token,
        granted_scopes=_granted(creds),
        access_token=creds.token,
        google_id=claims.get("sub"),
    )


def revoke(token: str) -> bool:
    """Withdraw the permission a token stands for. True when Google confirms, or says it was withdrawn already. Never
    raises: the caller has its own token to delete whatever Google does."""
    forbid_in_demo("Google sign-in")
    try:
        res = requests.post(REVOKE_URI, data={"token": token}, timeout=10)
        return res.status_code == 200 or (res.status_code == 400 and res.json().get("error") in _ALREADY_REVOKED)
    except Exception as e:  # noqa: BLE001 - only the type and location are logged
        logs.failure("withdrawing Gmail access", e)
        return False
