"""The Google account that sends the invitation e-mails: connected by the owner, used for messages.send and nothing else.

One row of the owner's sync_state, `invite_sender`: {"id", "email", "google_id", "token": <sealed>, "connected_at",
"stopped_at"?}. It may be any Google account. No answer, log line or download holds the token.

"Stopped" means that Google takes this permission no longer: only connecting the address again helps. Google may end every
permission an account gave this app when one of them is withdrawn. So where somebody in the app uses the same account, the
page warns before the click (`also_used_by`), and no permission is withdrawn here that nobody asked to end.
"""
import base64
import secrets
import threading
from datetime import datetime, timezone
from typing import Any

import requests
from urllib3.exceptions import MaxRetryError, NewConnectionError

from . import crypto, gmail_link, logs, oauth, people, state_repo
from .config import Settings
from .db import user_db
from .demo.guard import forbid_in_demo

KEY = "invite_sender"
OFF, ON, STOPPED = "off", "on", "stopped"
TOKEN_URI = "https://oauth2.googleapis.com/token"
SEND_URI = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
REFRESH_TIMEOUT = 10  # seconds
SEND_TIMEOUT = (5, 20)  # seconds to connect, and to answer

# What became of one e-mail, and why it was not sent (see invitations.py, which adds reasons of its own).
SENT, NOT_SENT, UNCLEAR = "sent", "not_sent", "unclear"
UNREACHABLE, REFUSED = "unreachable", "refused"
_NO_PERMISSION = ("insufficientpermissions", "access_token_scope_insufficient", "insufficient authentication scopes")

_changing = threading.Lock()  # one change of the row at a time


def record(owner: people.Person) -> dict[str, Any] | None:
    return state_repo.get_state(user_db(owner), KEY) or None


def _token(rec: dict[str, Any], s: Settings) -> str | None:
    """None: it cannot be opened (was the encryption key changed?), so it is as good as withdrawn."""
    try:
        return crypto.open_token(rec["token"], s)
    except (crypto.DecryptError, KeyError, TypeError, ValueError, AttributeError):
        return None


def _works(rec: dict[str, Any] | None, s: Settings) -> bool:
    return bool(rec) and not rec.get("stopped_at") and _token(rec, s) is not None


def _own_gmail(owner: people.Person, rec: dict[str, Any]) -> bool:
    """Is it the account whose mail the app reads for the owner?"""
    state, connection = gmail_link.state(user_db(owner))
    if state != gmail_link.CONNECTED:
        return False
    key = people.email_key((connection or {}).get("email") or owner.email)
    return key == people.email_key(rec["email"]) or (
        key == people.email_key(owner.email) and bool(owner.google_id) and owner.google_id == rec.get("google_id"))


def sends_from_own_gmail(owner: people.Person, s: Settings) -> bool:
    rec = record(owner)
    return _works(rec, s) and _own_gmail(owner, rec)


def also_used_by(owner: people.Person, rec: dict[str, Any]) -> str | None:
    """Who else would notice if this account's permissions ended. Whether a person on the list has connected Gmail is not
    looked at: the owner is not to learn it here."""
    if _own_gmail(owner, rec):
        return "you"
    return "person" if people.with_account(rec["email"], rec.get("google_id")) - {owner.id} else None


def _same_account(rec: dict[str, Any], email: str, google_id: str | None) -> bool:
    return people.email_key(rec["email"]) == people.email_key(email) or (
        bool(google_id) and rec.get("google_id") == google_id)


def is_sending_account(email: str, google_id: str | None) -> bool:
    """Asked for anybody who connects Gmail."""
    owner = people.owner()
    rec = record(owner) if owner else None
    return bool(rec) and _same_account(rec, email, google_id)


def status(owner: people.Person, s: Settings) -> dict[str, Any]:
    """What the owner sees of it."""
    rec = record(owner)
    if not rec:
        return {"state": OFF, "email": None, "connected_at": None, "also_used_by": None}
    return {"state": ON if _works(rec, s) else STOPPED, "email": rec["email"], "connected_at": rec["connected_at"],
            "also_used_by": also_used_by(owner, rec)}


def connect(owner: people.Person, email: str, google_id: str | None, token: str, s: Settings) -> None:
    with _changing:
        old = record(owner)
        new = {"id": secrets.token_hex(8), "email": email, "google_id": google_id, "token": crypto.seal_token(token, s),
               "connected_at": datetime.now(timezone.utc).isoformat()}
        state_repo.set_state(user_db(owner), KEY, new)
    if not _works(old, s):
        return
    if not _same_account(old, email, google_id) and also_used_by(owner, old) is None:
        gmail_link.withdraw_at_google(old["token"], s)


def disconnect(owner: people.Person, s: Settings) -> bool:
    """Forget the address, then withdraw the permission. True when Google confirmed it in this call."""
    with _changing:
        rec = record(owner)
        state_repo.delete_state(user_db(owner), KEY)
    return bool(rec) and gmail_link.withdraw_at_google(rec.get("token"), s)


def forget_account(person: people.Person, s: Settings) -> bool | None:
    """Somebody is gone. If the invitations went out from their account, that ends as with a disconnect. True: Google
    confirmed it. False: the permission may still be there. None: it was not their account. Never raises: they stay
    deleted whatever happens here."""
    withdrawn = None
    try:
        owner = people.owner()
        while owner:  # again after Google was asked: the same account may have been connected anew meanwhile
            with _changing:
                rec = record(owner)
                if not rec or not _same_account(rec, person.email, person.google_id):
                    break
                state_repo.delete_state(user_db(owner), KEY)
            withdrawn = gmail_link.withdraw_at_google(rec.get("token"), s) and withdrawn is not False
    except Exception as e:  # noqa: BLE001 - only the type and location are logged
        logs.failure("forgetting the sending address of a person who is gone", e)
        return False
    return withdrawn


def _stop(owner: people.Person, rec: dict[str, Any]) -> tuple[str, str]:
    """Google no longer takes the permission. Noted only on that very connection: one made meanwhile is another."""
    try:
        with _changing:
            now = record(owner)
            if now and now.get("id") == rec.get("id") and not now.get("stopped_at"):
                stopped_at = datetime.now(timezone.utc).isoformat()
                state_repo.change_state(user_db(owner), KEY, {**now, "stopped_at": stopped_at})
    except Exception as e:  # noqa: BLE001 - the next e-mail finds it out again; only the type and location are logged
        logs.failure("noting that the sending address has stopped", e)
    return NOT_SENT, STOPPED


def _error_answer(what: str, status: int) -> tuple[str, str]:
    logs.log.warning("%s: Google answered %s", what, status)
    return NOT_SENT, UNREACHABLE if status >= 500 else REFUSED


def _never_connected(e: requests.RequestException) -> bool:
    """Is it certain that nothing was handed over?"""
    if isinstance(e, requests.ConnectTimeout):
        return True
    cause = e.args[0] if e.args else None
    return isinstance(cause, MaxRetryError) and isinstance(cause.reason, NewConnectionError)


def send(owner: people.Person, rec: dict[str, Any], message: bytes, s: Settings) -> tuple[str, str | None]:
    """Give Gmail one finished message, once. Returns (sent | not_sent | unclear, the reason if not sent). Google's own
    words are neither passed on nor logged."""
    forbid_in_demo("Gmail")
    token = None if rec.get("stopped_at") else _token(rec, s)
    if token is None:
        return NOT_SENT, STOPPED

    try:
        res = requests.post(TOKEN_URI, timeout=REFRESH_TIMEOUT, allow_redirects=False, data={
            "grant_type": "refresh_token", "refresh_token": token, "client_id": s.google_client_id,
            "client_secret": s.google_client_secret})
        said = res.json() if res.status_code in (200, 400) else {}
        access, error = said.get("access_token"), said.get("error")
    except Exception as e:  # noqa: BLE001 - only the type and location are logged
        logs.failure("refreshing the sending permission", e)
        return NOT_SENT, UNREACHABLE
    if res.status_code == 400 and error == "invalid_grant":
        return _stop(owner, rec)
    if res.status_code != 200 or not access:
        return _error_answer("refreshing the sending permission", res.status_code)

    try:
        res = requests.post(SEND_URI, timeout=SEND_TIMEOUT, allow_redirects=False,
                            headers={"Authorization": f"Bearer {access}"},
                            json={"raw": base64.urlsafe_b64encode(message).decode()})
    except Exception as e:  # noqa: BLE001 - only the type and location are logged
        logs.failure("sending an invitation e-mail", e)
        if isinstance(e, requests.RequestException) and _never_connected(e):
            return NOT_SENT, UNREACHABLE
        return UNCLEAR, None
    if 200 <= res.status_code < 300:
        return SENT, None
    if res.status_code == 403 and any(word in res.text.lower() for word in _NO_PERMISSION):
        return _stop(owner, rec)
    return _error_answer("sending an invitation e-mail", res.status_code)
