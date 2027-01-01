from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from .. import auth_sessions, crypto, gmail_link, invite_sender, oauth, people, welcome, zone
from ..auth import current_person, require_user
from ..config import Settings, get_settings
from ..db import user_db

router = APIRouter(prefix="/auth", tags=["auth"])

# The session a browser had when a sign-in began, kept in its cookie under this name: it signs nobody in.
PREVIOUS_SID = "previous_sid"
# Where a browser goes back to after connecting Gmail: Settings, or the welcome steps when it came from there.
CONNECT_FROM, FROM_WELCOME = "connect_from", "welcome"


def _to_frontend(path: str = "/", **params: str) -> RedirectResponse:
    base = get_settings().frontend_url.rstrip("/")
    qs = f"?{urlencode(params)}" if params else ""
    return RedirectResponse(f"{base}{path}{qs}", status_code=302)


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
def login(request: Request, tz: str | None = None):
    """Sign in: asks Google who you are and nothing else. The Gmail connection is not touched. `tz` is the browser's
    time zone, kept for a first sign-in; anything that is not one is ignored."""
    s = get_settings()
    if s.auth_disabled:
        return _to_frontend("/")
    _require_configured(s)
    _start_over(request, request.session.get("sid") or request.session.get(PREVIOUS_SID))
    return _to_google(request, oauth.start, s, time_zone=tz if people.is_time_zone(tz) else None)


def _start_over(request: Request, previous: str | None) -> None:
    """An empty cookie that remembers which session to end once somebody has signed in. Not ended any sooner: a link
    on another site could then sign people out."""
    request.session.clear()
    if previous:
        request.session[PREVIOUS_SID] = previous


@router.get("/connect-gmail")
def connect_gmail(request: Request, came_from: str | None = Query(default=None, alias="from")):
    """Give a signed-in user the Gmail permission screen. The session is kept whatever happens there. `from` is never an
    address: the one word that counts leads back to the welcome steps."""
    s = get_settings()
    if s.auth_disabled:
        return _to_frontend("/settings")
    if not current_person(request):
        return _to_frontend("/login")
    _require_configured(s)
    request.session.pop(CONNECT_FROM, None)
    if came_from == FROM_WELCOME:
        request.session[CONNECT_FROM] = FROM_WELCOME
    return _to_google(request, oauth.start_connect, s, purpose="connect", session=request.session.get("sid"))


@router.get("/connect-sending")
def connect_sending(request: Request):
    """Give the owner Google's screen for the address that sends the invitations. Any Google account may be chosen."""
    s = get_settings()
    if s.auth_disabled:
        return _to_frontend("/settings")
    person = current_person(request)
    if not person:
        return _to_frontend("/login")
    if not person.is_owner:
        return _to_frontend("/")
    _require_configured(s)
    return _to_google(request, oauth.start_sending, s, purpose="connect", session=request.session.get("sid"))


@router.get("/callback")
def callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
    s = get_settings()
    pending = auth_sessions.oauth_take(request.session.pop("oauth", None))
    back_to = "/welcome" if request.session.pop(CONNECT_FROM, None) == FROM_WELCOME else "/settings"
    if pending and pending.purpose == "connect" and pending.state.startswith(oauth.SEND_STATE):
        return _finish_sending(request, s, pending, code, state, error)
    if pending and pending.purpose == "connect":
        return _finish_connect(request, s, pending, code, state, error, back_to)
    # Signing in starts by ending the session, so whoever still has one was connecting Gmail, too long ago to say more.
    stale = not pending or not state or state != pending.state
    if stale and (person := current_person(request)):
        # The browser's own state chooses between two notices here, and nothing else.
        if person.is_owner and not pending and (state or "").startswith(oauth.SEND_STATE):
            return _to_frontend("/settings", sending="expired")
        return _to_frontend(back_to, gmail="expired")

    if error:  # e.g. user pressed Cancel on the consent screen
        return _to_frontend("/login", error="denied")
    if not code or stale:
        return _to_frontend("/login", error="state")

    try:
        result = oauth.exchange_code(s, code, state, pending.verifier)
    except Exception:  # bad/expired code, token verification failure, network
        return _to_frontend("/login", error="exchange")

    # Only people on the invite list. Nothing is stored for anyone else, and every refusal looks the same.
    person = people.sign_in(
        email=result.email, google_id=result.google_id, name=result.name, picture=result.picture,
        time_zone=pending.time_zone,
    ) if result.email_verified else None
    previous = request.session.get(PREVIOUS_SID)
    _start_over(request, previous)  # fresh session on login
    if person is None:
        return _to_frontend("/login", error="not_allowed")
    sid = auth_sessions.create(person.id)
    if not people.is_active(person.id):  # blocked between the two steps
        auth_sessions.end_all(person.id)
        return _to_frontend("/login", error="not_allowed")
    auth_sessions.revoke(previous)  # a copy of the old cookie, whoever's it was, no longer works
    request.session.pop(PREVIOUS_SID, None)
    request.session["sid"] = sid
    return _to_frontend("/")


def _finish_connect(
    request: Request, s: Settings, pending: auth_sessions.Pending, code: str | None, state: str | None, error: str | None,
    back_to: str,
) -> RedirectResponse:
    """Back from the Gmail permission screen. Nothing is stored unless the answer is `connected`."""

    def answer(outcome: str) -> RedirectResponse:
        return _to_frontend(back_to, gmail=outcome)

    person = current_person(request)
    if not person:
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

    client = user_db(person)
    # A member connects their own mail only: the address and the Google account they sign in with. The owner may reconnect
    # the address that was connected before; if that is another mailbox, it has another Google account than the sign-in.
    connected = (gmail_link.record(client) or {}).get("email") if person.is_owner else None
    expected = people.email_key(connected or person.email)
    own = expected == people.email_key(person.email)
    theirs = people.belongs_to_another(result.email, result.google_id, person.id)
    if (not result.email_verified or theirs or people.email_key(result.email) != expected
            or (own and person.google_id and result.google_id != person.google_id)):
        token = result.refresh_token or result.access_token
        # Somebody else's account is not withdrawn: that would end THEIR connection. Nor is the one that sends the
        # invitations: that would stop them.
        kept = theirs or invite_sender.is_sending_account(result.email, result.google_id)
        withdrawn = bool(token) and not kept and oauth.revoke(token)
        return answer("wrong_account" if withdrawn else "wrong_account_not_withdrawn")
    # Right account without the permission: not withdrawn, that would end a connection it may already have.
    if oauth.GMAIL_SCOPE not in result.granted_scopes:
        return answer("not_ticked")
    if not result.refresh_token:
        return answer("no_refresh_token")
    with people.changing(person.id):
        if not current_person(request):  # blocked, signed out or deleted while Google was answering
            if people.get(person.id) is None:  # nobody is left who could withdraw it
                oauth.revoke(result.refresh_token)
            return _to_frontend("/login")
        gmail_link.connect(client, result.email, crypto.seal_token(result.refresh_token, s))
    return answer("connected")


def _finish_sending(
    request: Request, s: Settings, pending: auth_sessions.Pending, code: str | None, state: str | None, error: str | None
) -> RedirectResponse:
    """Back from Google's screen for the sending address. Nothing is stored unless the answer is `connected`, and a refusal
    withdraws nothing: that could end the Gmail connection of whoever has this account."""

    def answer(outcome: str) -> RedirectResponse:
        return _to_frontend("/settings", sending=outcome)

    person = current_person(request)
    if not person:
        return _to_frontend("/login")
    if not person.is_owner:
        return _to_frontend("/")
    if not auth_sessions.same_session(request.session.get("sid"), pending.session):
        return answer("expired")
    if error:
        return answer("cancelled")
    if not code or not state or state != pending.state:
        return answer("expired")
    try:
        result = oauth.exchange_code(s, code, state, pending.verifier, scopes=oauth.SEND_SCOPES)
    except Exception:
        return answer("failed")
    if not result.email_verified or not people.is_address(result.email):
        return answer("failed")
    if oauth.SEND_SCOPE not in result.granted_scopes:
        return answer("not_granted")
    if not result.refresh_token:
        return answer("no_refresh_token")
    now = current_person(request)  # signed out while Google was answering?
    if not now or not now.is_owner:
        return _to_frontend("/login")
    invite_sender.connect(now, result.email, result.google_id, result.refresh_token, s)
    return answer("connected")


@router.post("/logout")
def logout(request: Request) -> dict:
    """Ends this session on the server too: a copy of the old cookie no longer works. Also the one from before a sign-in
    that was begun and given up."""
    auth_sessions.revoke(request.session.get("sid"))
    auth_sessions.revoke(request.session.get(PREVIOUS_SID))
    request.session.clear()
    return {"ok": True}


def _me(person: people.Person, time_zone: str) -> dict:
    return {"id": person.id, "email": person.email, "name": person.name, "picture": person.picture,
            "role": people.OWNER if person.is_owner else people.MEMBER, "time_zone": time_zone,
            "welcome": welcome.shown_to(person)}


@router.get("/me")
def me(person: people.Person = Depends(require_user)) -> dict:
    return _me(person, person.time_zone)


class MeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    time_zone: str = Field(max_length=64)


@router.patch("/me")
def update_me(body: MeIn, person: people.Person = Depends(require_user)) -> dict:
    if not people.is_time_zone(body.time_zone):
        raise HTTPException(422, "That is not a time zone.")
    people.set_time_zone(person.id, body.time_zone)
    zone.use(body.time_zone)
    return _me(person, body.time_zone)
