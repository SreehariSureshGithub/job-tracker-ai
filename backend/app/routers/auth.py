from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from .. import auth_sessions, crypto, oauth, state_repo
from ..auth import is_allowed, require_user
from ..config import get_settings
from ..db import get_client

router = APIRouter(prefix="/auth", tags=["auth"])


def _to_frontend(path: str = "/", **params: str) -> RedirectResponse:
    base = get_settings().frontend_url.rstrip("/")
    qs = f"?{urlencode(params)}" if params else ""
    return RedirectResponse(f"{base}{path}{qs}", status_code=302)


@router.get("/login")
def login(request: Request):
    s = get_settings()
    if s.auth_disabled:
        return _to_frontend("/")
    if not s.allowed_email or not s.session_secret:
        raise HTTPException(500, "Sign-in is not configured on the server.")
    try:
        url, state, verifier = oauth.start(s)
    except RuntimeError as e:
        raise HTTPException(500, "Sign-in is not configured on the server.") from e
    # The state and PKCE verifier stay on the server; the cookie only carries a random id for this attempt.
    request.session.clear()
    request.session["oauth"] = auth_sessions.oauth_begin(state, verifier)
    return RedirectResponse(url, status_code=302)


@router.get("/callback")
def callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
    s = get_settings()
    pending = auth_sessions.oauth_take(request.session.pop("oauth", None))
    expected_state, verifier = pending if pending else (None, None)

    if error:  # e.g. user pressed Cancel on the consent screen
        return _to_frontend("/login", error="denied")
    if not code or not state or not expected_state or state != expected_state or not verifier:
        return _to_frontend("/login", error="state")

    try:
        result = oauth.exchange_code(s, code, state, verifier)
    except Exception:  # bad/expired code, token verification failure, network
        return _to_frontend("/login", error="exchange")

    # Single-user app: only the owner may log in. Nothing is stored for anyone else.
    if not result.email_verified or not is_allowed(result.email):
        request.session.clear()
        return _to_frontend("/login", error="not_allowed")

    if oauth.GMAIL_SCOPE not in result.granted_scopes:  # user unticked Gmail access
        request.session.clear()
        return _to_frontend("/login", error="gmail_scope")

    client = get_client()
    if result.refresh_token:
        state_repo.set_state(
            client,
            state_repo.TOKEN_KEY,
            crypto.seal_token(result.refresh_token, s),
        )
    elif not state_repo.get_state(client, state_repo.TOKEN_KEY):
        return _to_frontend("/login", error="no_refresh_token")

    request.session.clear()  # fresh session on login
    request.session["sid"] = auth_sessions.create(result.email, result.name, result.picture)
    return _to_frontend("/")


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
