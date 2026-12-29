from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from .. import auth_sessions, crypto, gmail_link, oauth
from ..auth import is_allowed, require_user
from ..config import Settings, get_settings
from ..db import get_client

router = APIRouter(prefix="/auth", tags=["auth"])


def _to_frontend(path: str = "/", **params: str) -> RedirectResponse:
    base = get_settings().frontend_url.rstrip("/")
    qs = f"?{urlencode(params)}" if params else ""
    return RedirectResponse(f"{base}{path}{qs}", status_code=302)


def _signed_in(request: Request) -> str | None:
    try:
        return require_user(request)
    except HTTPException:
        return None


def _require_configured(s: Settings) -> None:
    if not s.allowed_email or not s.session_secret:
        raise HTTPException(500, "Sign-in is not configured on the server.")


def _to_google(request: Request, start, s: Settings, **pending) -> RedirectResponse:
    """The state and PKCE verifier stay on the server; the cookie only carries a random id for this attempt."""
    try:
        url, state, verifier = start(s)
    except RuntimeError as e:
        raise HTTPException(500, "Sign-in is not configured on the server.") from e
    request.session["oauth"] = auth_sessions.oauth_begin(state, verifier, **pending)
    return RedirectResponse(url, status_code=302)


@router.get("/login")
def login(request: Request):
    """Sign in: asks Google who you are and nothing else. The Gmail connection is not touched."""
    s = get_settings()
    if s.auth_disabled:
        return _to_frontend("/")
    _require_configured(s)
    request.session.clear()
    return _to_google(request, oauth.start, s)


@router.get("/connect-gmail")
def connect_gmail(request: Request):
    """Give a signed-in user the Gmail permission screen. The session is kept whatever happens there."""
    s = get_settings()
    if s.auth_disabled:
        return _to_frontend("/settings")
    if not _signed_in(request):
        return _to_frontend("/login")
    _require_configured(s)
    return _to_google(request, oauth.start_connect, s, purpose="connect", session=request.session.get("sid"))


@router.get("/callback")
def callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
    s = get_settings()
    pending = auth_sessions.oauth_take(request.session.pop("oauth", None))
    if pending and pending.purpose == "connect":
        return _finish_connect(request, s, pending, code, state, error)
    # Signing in starts by ending the session, so whoever still has one was connecting Gmail, too long ago to say more.
    stale = not pending or not state or state != pending.state
    if stale and _signed_in(request):
        return _to_frontend("/settings", gmail="expired")

    if error:  # e.g. user pressed Cancel on the consent screen
        return _to_frontend("/login", error="denied")
    if not code or stale:
        return _to_frontend("/login", error="state")

    try:
        result = oauth.exchange_code(s, code, state, pending.verifier)
    except Exception:  # bad/expired code, token verification failure, network
        return _to_frontend("/login", error="exchange")

    # Single-user app: only the owner may log in. Nothing is stored for anyone else.
    if not result.email_verified or not is_allowed(result.email):
        request.session.clear()
        return _to_frontend("/login", error="not_allowed")

    request.session.clear()  # fresh session on login
    request.session["sid"] = auth_sessions.create(result.email, result.name, result.picture)
    return _to_frontend("/")


def _finish_connect(
    request: Request, s: Settings, pending: auth_sessions.Pending, code: str | None, state: str | None, error: str | None
) -> RedirectResponse:
    """Back from the Gmail permission screen. Nothing is stored unless the answer is `connected`."""

    def answer(outcome: str) -> RedirectResponse:
        return _to_frontend("/settings", gmail=outcome)

    signed_in = _signed_in(request)
    if not signed_in:
        return _to_frontend("/login")
    if not auth_sessions.same_session(request.session.get("sid"), pending.session):
        return answer("expired")
    if error:
        return answer("cancelled")
    if not code or not state or state != pending.state:
        return answer("expired")
    try:
        result = oauth.exchange_code(s, code, state, pending.verifier)
    except Exception:
        return answer("failed")

    client = get_client()
    expected = (gmail_link.record(client) or {}).get("email") or signed_in
    if not result.email_verified or result.email.strip().lower() != expected.strip().lower():
        token = result.refresh_token or result.access_token
        withdrawn = bool(token) and oauth.revoke(token)
        return answer("wrong_account" if withdrawn else "wrong_account_not_withdrawn")
    # Right account without the permission: not withdrawn, that would end a connection it may already have.
    if oauth.GMAIL_SCOPE not in result.granted_scopes:
        return answer("not_ticked")
    if not result.refresh_token:
        return answer("no_refresh_token")
    gmail_link.connect(client, result.email, crypto.seal_token(result.refresh_token, s))
    return answer("connected")


@router.post("/logout")
def logout(request: Request) -> dict:
    """Ends this session on the server too: a copy of the old cookie no longer works."""
    auth_sessions.revoke(request.session.get("sid"))
    request.session.clear()
    return {"ok": True}


@router.get("/me")
def me(request: Request, email: str = Depends(require_user)) -> dict:
    rec = getattr(request.state, "user", None) or {}
    return {"email": email, "name": rec.get("name"), "picture": rec.get("picture")}
