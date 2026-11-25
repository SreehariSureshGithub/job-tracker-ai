"""Gmail access using the stored (encrypted) refresh token. Read-only scope."""
from dataclasses import dataclass
from typing import Any

from google.auth.exceptions import RefreshError, TransportError
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from . import crypto, state_repo
from .config import Settings
from .oauth import GMAIL_SCOPE

TOKEN_URI = "https://oauth2.googleapis.com/token"


class ReconnectRequired(Exception):
    """Refresh token missing, revoked or expired (Testing-mode tokens expire after ~7 days)."""


def load_refresh_token(client, s: Settings) -> str | None:
    stored = state_repo.get_state(client, state_repo.TOKEN_KEY)
    if not stored:
        return None
    return crypto.decrypt(stored["ciphertext"], s.session_secret)


def get_credentials(client, s: Settings) -> Credentials:
    """Return fresh credentials, or raise ReconnectRequired."""
    try:
        token = load_refresh_token(client, s)
    except crypto.DecryptError as e:
        raise ReconnectRequired(str(e)) from e
    if not token:
        raise ReconnectRequired("Gmail has not been connected yet")
    creds = Credentials(
        token=None,
        refresh_token=token,
        token_uri=TOKEN_URI,
        client_id=s.google_client_id,
        client_secret=s.google_client_secret,
        scopes=[GMAIL_SCOPE],
    )
    try:
        creds.refresh(GoogleRequest())
    except RefreshError as e:  # invalid_grant: revoked, expired or password changed
        raise ReconnectRequired("Google rejected the stored token (invalid_grant)") from e
    return creds


def gmail_service(creds: Credentials):
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def status(client, s: Settings) -> dict[str, Any]:
    try:
        creds = get_credentials(client, s)
        profile = gmail_service(creds).users().getProfile(userId="me").execute()
    except ReconnectRequired as e:
        return {"connected": False, "reconnect_required": True, "reason": str(e)}
    except (HttpError, TransportError) as e:
        return {"connected": False, "reconnect_required": False, "reason": f"Gmail unreachable: {type(e).__name__}"}
    return {
        "connected": True,
        "reconnect_required": False,
        "email": profile.get("emailAddress"),
        "messages_total": profile.get("messagesTotal"),
        "threads_total": profile.get("threadsTotal"),
    }
