from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from .. import crypto, oauth, state_repo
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
        raise HTTPException(500, "ALLOWED_EMAIL and SESSION_SECRET must be set in backend/.env")
    try:
        url, state, verifier = oauth.start(s)
    except RuntimeError as e:
        raise HTTPException(500, str(e)) from e
    request.session["oauth_state"] = state
    request.session["oauth_verifier"] = verifier
    return RedirectResponse(url, status_code=302)


@router.get("/callback")
def callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
    s = get_settings()
    expected_state = request.session.pop("oauth_state", None)
    verifier = request.session.pop("oauth_verifier", None)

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
            {"v": 1, "ciphertext": crypto.encrypt(result.refresh_token, s.session_secret)},
        )
    elif not state_repo.get_state(client, state_repo.TOKEN_KEY):
        return _to_frontend("/login", error="no_refresh_token")

    request.session.clear()  # fresh session on login
    request.session["email"] = result.email
    request.session["name"] = result.name
    request.session["picture"] = result.picture
    return _to_frontend("/")


@router.post("/logout")
def logout(request: Request) -> dict:
    request.session.clear()
    return {"ok": True}


@router.get("/me")
def me(request: Request, email: str = Depends(require_user)) -> dict:
    return {"email": email, "name": request.session.get("name"), "picture": request.session.get("picture")}
