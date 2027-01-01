"""Who may use the app: the `users` table, which is the invite list and each person's role, status and time zone.

This module works across people, so it uses the unscoped client. It never reads anybody's applications or mail; of the
owner's own data it reads one thing, the address of their Gmail connection.

Refusals at sign-in are all alike: no address, no reason and no difference in the steps taken tells a stranger whether
an address is on the list.
"""
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from zoneinfo import available_timezones

from postgrest.exceptions import APIError

from . import auth_sessions, gmail_link, sync_gate
from .config import get_settings
from .constants import DISPLAY_TZ
from .db import system_client, user_db

TABLE = "users"
OWNER, MEMBER = "owner", "member"
INVITED, ACTIVE, BLOCKED = "invited", "active", "blocked"
_COLUMNS = "id,email,name,picture,role,status,time_zone,google_id,joined_at,last_sign_in_at,created_at,welcomed_at"
_GMAIL_DOMAINS = ("gmail.com", "googlemail.com")
_ADDRESS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_UNIQUE_VIOLATION, _CHECK_VIOLATION = "23505", "23514"


class Refused(Exception):
    """A change to the list that is not made, with what to tell the owner."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def email_key(address: str | None) -> str:
    """The same account written differently gives the same key. Must agree with public.email_key in the database."""
    a = address or ""
    a = a.lower() if a.isascii() else a  # as the database, which lowers ASCII only; other letters match nothing
    local, at, domain = a.rpartition("@")
    if at and domain in _GMAIL_DOMAINS:
        return local.split("+", 1)[0].replace(".", "") + "@gmail.com"
    return a


def is_address(address: str) -> bool:
    """An ASCII address with something in front of the @ once Gmail's dots and "+" part are gone."""
    return (len(address) <= 254 and address.isascii() and bool(_ADDRESS.fullmatch(address))
            and not email_key(address).startswith("@"))


def is_time_zone(name: str | None) -> bool:
    return bool(name) and name != "localtime" and name in available_timezones()


@dataclass(frozen=True)
class Person:
    id: str
    email: str
    name: str | None = None
    picture: str | None = None
    role: str = MEMBER
    status: str = INVITED
    time_zone: str = DISPLAY_TZ
    google_id: str | None = None
    welcomed_at: str | None = None  # when the welcome steps ended (see welcome.py)

    @property
    def is_owner(self) -> bool:
        """The role AND the address: if the two disagree, nobody is the owner."""
        allowed = email_key(get_settings().allowed_email.strip())
        return self.role == OWNER and bool(allowed) and email_key(self.email) == allowed


def _person(row: dict[str, Any]) -> Person:
    return Person(id=str(row["id"]), email=row["email"], name=row.get("name"), picture=row.get("picture"),
                  role=row["role"], status=row["status"], time_zone=row.get("time_zone") or DISPLAY_TZ,
                  google_id=row.get("google_id"), welcomed_at=row.get("welcomed_at"))


def public(row: dict[str, Any]) -> dict[str, Any]:
    """What the owner sees of a person: the list entry, never anything they track."""
    return {"id": str(row["id"]), "email": row["email"], "role": row["role"], "status": row["status"],
            "invited_at": row.get("created_at"), "joined_at": row.get("joined_at"),
            "last_sign_in_at": row.get("last_sign_in_at")}


def _users():
    return system_client().table(TABLE)


def _row(column: str, value: str) -> dict[str, Any] | None:
    found = _users().select(_COLUMNS).eq(column, value).limit(1).execute().data
    return found[0] if found else None


def get(user_id: str) -> Person | None:
    row = _row("id", user_id)
    return _person(row) if row else None


def find(address: str) -> Person | None:
    row = _row("email_key", email_key(address))
    return _person(row) if row else None


def owner() -> Person | None:
    row = _row("role", OWNER)
    person = _person(row) if row else None
    return person if person and person.is_owner else None


def is_active(user_id: str) -> bool:
    """Read now, never from a cache: a sync asks this before it goes on."""
    person = get(user_id)
    return person is not None and person.status == ACTIVE


def _is_owners_mailbox(address: str, owner_row: dict[str, Any]) -> bool:
    """The mailbox the owner's Gmail connection names, connected or disconnected. It may be another than the address
    the owner signs in with, and the list does not know it."""
    connected = (gmail_link.record(user_db(_person(owner_row))) or {}).get("email")
    return bool(connected) and email_key(address) == email_key(connected)


def with_account(address: str, google_id: str | None) -> set[str]:
    """The ids of the people on the list who sign in with this Google account."""
    rows = [_row("email_key", email_key(address)), _row("google_id", google_id) if google_id else None]
    return {str(row["id"]) for row in rows if row}


def belongs_to_another(address: str, google_id: str | None, user_id: str) -> bool:
    """Is this Google account somebody else's: of a person on the list, or the owner's connected mailbox?"""
    if with_account(address, google_id) - {user_id}:
        return True
    owner_row = _row("role", OWNER)
    return bool(owner_row) and str(owner_row["id"]) != user_id and _is_owners_mailbox(address, owner_row)


# ---- signing in ------------------------------------------------------------------------------------------------


def _create_owner(address: str) -> dict[str, Any] | None:
    """The first sign-in of ALLOWED_EMAIL on a database without an owner."""
    try:
        _users().insert({"email": address, "role": OWNER, "status": ACTIVE, "time_zone": DISPLAY_TZ}).execute()
    except APIError as e:
        if getattr(e, "code", None) != _UNIQUE_VIOLATION:  # two first sign-ins at once: the other one made it
            raise
    return _row("email_key", email_key(address))


def sign_in(*, email: str, google_id: str | None, name: str | None, picture: str | None,
            time_zone: str | None = None) -> Person | None:
    """The person behind a Google account that Google has verified, or None: may not sign in. `time_zone` is the
    browser's, taken at a member's first sign-in only."""
    address = email or ""
    if not google_id or not is_address(address):
        return None
    key, allowed = email_key(address), email_key(get_settings().allowed_email.strip())
    # The address last: an owner made meanwhile by the same person on another device is then found as `row`.
    same_account, owner_row, row = _row("google_id", google_id), _row("role", OWNER), _row("email_key", key)
    if row is None:
        if key != allowed or owner_row or same_account:
            return None
        row = _create_owner(address)
        if row is None:
            return None
    if (row["status"] == BLOCKED
            or row.get("google_id") not in (None, google_id)
            or (same_account and same_account["id"] != row["id"])
            or (row["role"] == OWNER and key != allowed)):
        return None

    if row.get("google_id") is None:
        try:
            (_users().update({"google_id": google_id}).eq("id", row["id"]).is_("google_id", "null")
             .neq("status", BLOCKED).execute())
        except APIError as e:
            if getattr(e, "code", None) == _UNIQUE_VIOLATION:
                return None
            raise
    now = datetime.now(timezone.utc).isoformat()
    changes = {"email": address, "name": name, "picture": picture, "last_sign_in_at": now, "status": ACTIVE}
    if row.get("joined_at") is None:
        changes["joined_at"] = now
        if row["role"] != OWNER:
            changes["time_zone"] = time_zone if is_time_zone(time_zone) else DISPLAY_TZ
    # Only while it is still this account and not blocked: a block made meanwhile must not be undone here.
    _users().update(changes).eq("id", row["id"]).eq("google_id", google_id).neq("status", BLOCKED).execute()
    person = get(row["id"])
    if person is None or person.status != ACTIVE or person.google_id != google_id:
        return None
    return person


# ---- the list, as the owner manages it -------------------------------------------------------------------------


def listing() -> list[dict[str, Any]]:
    rows = _users().select(_COLUMNS).order("created_at").execute().data
    return [public(r) for r in sorted(rows, key=lambda r: r["role"] != OWNER)]


def invite(address: str) -> dict[str, Any]:
    address = address.strip()
    if not is_address(address):
        raise Refused(422, "That is not an e-mail address.")
    listed = Refused(409, "That address is already on the list.")
    if _row("email_key", email_key(address)):
        raise listed
    owner_row = _row("role", OWNER)
    if owner_row and _is_owners_mailbox(address, owner_row):
        raise Refused(409, "That mailbox is connected to your own tracker, so it cannot be another person's.")
    try:
        rows = _users().insert({"email": address, "role": MEMBER, "status": INVITED}).execute().data
    except APIError as e:
        code = getattr(e, "code", None)
        if code == _UNIQUE_VIOLATION:
            raise listed from e
        if code == _CHECK_VIOLATION:  # step 1 of the migration lets nobody but the owner in
            raise Refused(409, "People can be added once the second database step is done.") from e
        raise
    return public(rows[0])


def _member(user_id: str) -> dict[str, Any]:
    try:
        uuid.UUID(user_id)
    except ValueError:
        row = None
    else:
        row = _row("id", user_id)
    if row is None:
        raise Refused(404, "Person not found.")
    if row["role"] == OWNER:
        raise Refused(422, "The owner cannot be blocked.")
    return row


_changing = sync_gate.KeyedLocks()


def changing(user_id: str):
    """Held while this person is blocked, unblocked, deleted, gets a Gmail connection or an invitation e-mail: one after
    the other, so that a deletion that fails does not undo a block made meanwhile, no permission arrives for somebody who
    is gone, and a double click sends one e-mail."""
    return _changing.get(str(user_id).lower())


def block(user_id: str) -> dict[str, Any]:
    """In this order: the status (from now on nothing lets them in), their sessions, then their running or waiting
    sync. Their data stays."""
    with changing(user_id):
        user_id = str(_member(user_id)["id"])
        _users().update({"status": BLOCKED}).eq("id", user_id).neq("role", OWNER).execute()
        try:
            auth_sessions.end_all(user_id)
        finally:
            sync_gate.stop(user_id)
        return public(_row("id", user_id))


def unblock(user_id: str) -> dict[str, Any]:
    with changing(user_id):
        row = _member(user_id)
        status = ACTIVE if row.get("joined_at") else INVITED
        _users().update({"status": status}).eq("id", row["id"]).eq("status", BLOCKED).execute()
        return public(_row("id", row["id"]))


def to_invite(user_id: str) -> dict[str, Any]:
    """The entry of somebody who may get the invitation e-mail: on the list and not joined yet."""
    try:
        uuid.UUID(user_id)
        row = _row("id", user_id)
    except ValueError:
        row = None
    if row is None:
        raise Refused(404, "Person not found.")
    if row["role"] == OWNER:
        raise Refused(409, "The owner needs no invitation.")
    if row["status"] == BLOCKED:
        raise Refused(409, "This person is blocked, so no e-mail was sent.")
    if row["status"] != INVITED or row.get("joined_at"):
        raise Refused(409, "This person has joined already, so no e-mail was sent.")
    return public(row)


def set_time_zone(user_id: str, name: str) -> None:
    _users().update({"time_zone": name}).eq("id", user_id).execute()
    auth_sessions.forget()


def set_welcomed(user_id: str) -> None:
    """The welcome steps are over, for good."""
    now = datetime.now(timezone.utc).isoformat()
    _users().update({"welcomed_at": now}).eq("id", user_id).is_("welcomed_at", "null").execute()
    auth_sessions.forget()


def listed(user_id: str) -> dict[str, Any]:
    """A person's own entry in the list, for their download."""
    row = _row("id", user_id)
    return public(row) if row else {}


# ---- leaving (see leaving.py, which says in which order) ---------------------------------------------------------


def same_text(typed: str, address: str) -> bool:
    """Was this address typed to confirm? Spaces around it and capitals do not matter."""
    return bool(address) and typed.strip().lower() == address.strip().lower()


def to_remove(user_id: str, typed: str) -> Person:
    """The person the owner wants removed, once their address has been typed."""
    try:
        uuid.UUID(user_id)
        row = _row("id", user_id)
    except ValueError:
        row = None
    if row is None:
        raise Refused(404, "Person not found.")
    if row["role"] == OWNER:
        raise Refused(400, "The owner cannot be removed.")
    if not same_text(typed, row["email"]):
        raise Refused(400, "That is not this person's address. Nothing was removed.")
    return _person(row)


def shut_out(user_id: str) -> None:
    """From now on nothing lets them in, and nothing they have open works."""
    _users().update({"status": BLOCKED}).eq("id", user_id).neq("role", OWNER).execute()
    auth_sessions.end_all(user_id)


def let_back(user_id: str, status: str) -> None:
    _users().update({"status": status}).eq("id", user_id).neq("role", OWNER).execute()


def delete_rows(user_id: str) -> None:
    """Every row of this person in every table, in one transaction. The database refuses it for the owner. Somebody who
    is gone already is no error."""
    system_client().rpc("delete_person", {"p_user": user_id}).execute()
    auth_sessions.forget()
