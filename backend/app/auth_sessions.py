"""Server-side sign-in sessions and pending Google logins, each a row of its own.

The signed cookie holds only a random id. The `sessions` row it points to is found by a SHA-256 hash of that id and
belongs to one user, so:
- logging out deletes the row, and a copy of the old cookie stops working (within CACHE_SECONDS on other processes;
  immediately on this one);
- a session ends ABSOLUTE_DAYS after sign-in however often it is used, or after IDLE_DAYS without use;
- blocking a person deletes their sessions, and a session of anybody not active is no session;
- each person has at most MAX_SESSIONS; nobody's sign-ins push another person's devices out;
- the cookie itself reveals nothing (no e-mail, no name, no PKCE verifier).
A login in progress belongs to nobody yet: it is a row of `sign_ins`.
"""
from __future__ import annotations

import hashlib
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, NamedTuple

from .db import system_client

if TYPE_CHECKING:
    from .people import Person

SESSIONS = "sessions"
SIGN_INS = "sign_ins"
ABSOLUTE_DAYS = 30
IDLE_DAYS = 14
TOUCH_EVERY = timedelta(hours=1)  # how often "last used" is written back
MAX_SESSIONS = 10
MAX_PENDING = 1000  # sign-ins in progress, of everybody together: high, so that one address cannot push out the others
OAUTH_TTL = timedelta(minutes=10)
CACHE_SECONDS = 30
MAX_CACHED = 1000

_lock = threading.Lock()
_cache: dict[str, tuple["Person | None", float]] = {}  # by session hash
_forgotten = 0  # raised by every clearing, so that a lookup already under way does not put back what was cleared


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _at(s: str) -> datetime:
    return datetime.fromisoformat(s)


def _alive(row: dict, now: datetime) -> bool:
    return now - _at(row["created_at"]) < timedelta(days=ABSOLUTE_DAYS) and now - _at(row["seen_at"]) < timedelta(days=IDLE_DAYS)


def forget(hashed: str | None = None) -> None:
    """Drop one cached lookup, or all of them."""
    global _forgotten
    with _lock:
        _forgotten += 1
        if hashed is None:
            _cache.clear()
        else:
            _cache.pop(hashed, None)


def create(user_id: str) -> str:
    """Start a session for this person; returns the raw id for the cookie."""
    raw = secrets.token_urlsafe(32)
    now = _now()
    client = system_client()
    client.table(SESSIONS).insert(
        {"id_hash": _hash(raw), "user_id": user_id, "created_at": now.isoformat(), "seen_at": now.isoformat()}
    ).execute()
    rows = (client.table(SESSIONS).select("id_hash,created_at,seen_at").eq("user_id", user_id)
            .order("created_at", desc=True).execute().data)
    live = [r["id_hash"] for r in rows if _alive(r, now)][:MAX_SESSIONS]  # keep the newest devices
    if stale := [r["id_hash"] for r in rows if r["id_hash"] not in live]:
        client.table(SESSIONS).delete().eq("user_id", user_id).in_("id_hash", stale).execute()
    forget()
    return raw


def lookup(raw: str | None) -> "Person | None":
    """The person of a live session, as their row is now, or None."""
    from . import people

    if not raw or not isinstance(raw, str):
        return None
    hashed, mono = _hash(raw), time.monotonic()
    with _lock:
        hit, seen_clearing = _cache.get(hashed), _forgotten
    if hit and mono - hit[1] < CACHE_SECONDS:
        return hit[0]
    now = _now()
    client = system_client()
    rows = client.table(SESSIONS).select("user_id,created_at,seen_at").eq("id_hash", hashed).limit(1).execute().data
    person = None
    if rows and _alive(rows[0], now):
        person = people.get(rows[0]["user_id"])
        if person is not None and person.status != people.ACTIVE:
            person = None
        if person is not None and now - _at(rows[0]["seen_at"]) > TOUCH_EVERY:
            client.table(SESSIONS).update({"seen_at": now.isoformat()}).eq("id_hash", hashed).execute()
    with _lock:
        if seen_clearing == _forgotten:  # nobody was signed out or blocked while this was being read
            if len(_cache) >= MAX_CACHED:
                _cache.clear()
            _cache[hashed] = (person, mono)
    return person


def revoke(raw: str | None) -> None:
    if not raw or not isinstance(raw, str):
        return
    system_client().table(SESSIONS).delete().eq("id_hash", _hash(raw)).execute()
    forget(_hash(raw))


def end_all(user_id: str) -> None:
    """Every device of one person, and what they had begun at Google and not come back from."""
    client = system_client()
    try:
        ended = client.table(SESSIONS).delete().eq("user_id", user_id).execute().data
        if hashes := [r["id_hash"] for r in ended or []]:
            client.table(SIGN_INS).delete().in_("session_hash", hashes).execute()
    finally:
        forget()


# ---- a Google login in progress (state + PKCE verifier stay on the server) -----------------------------------------


class Pending(NamedTuple):
    state: str
    verifier: str
    purpose: str  # "login" or "connect" (Gmail): kept here, never taken from the browser
    session: str | None  # for "connect": the hash of the session that started it
    time_zone: str | None  # for "login": the browser's, used at a first sign-in


def same_session(raw: str | None, hashed: str | None) -> bool:
    return bool(hashed) and isinstance(raw, str) and _hash(raw) == hashed


def oauth_begin(state: str, verifier: str, purpose: str = "login", session: str | None = None,
                time_zone: str | None = None) -> str:
    raw = secrets.token_urlsafe(32)
    now = _now()
    client = system_client()
    client.table(SIGN_INS).delete().lt("created_at", (now - OAUTH_TTL).isoformat()).execute()
    client.table(SIGN_INS).insert({
        "id_hash": _hash(raw), "state": state, "verifier": verifier, "purpose": purpose,
        "session_hash": _hash(session) if session else None, "time_zone": time_zone, "created_at": now.isoformat(),
    }).execute()
    last = (client.table(SIGN_INS).select("created_at").order("created_at", desc=True)
            .range(MAX_PENDING - 1, MAX_PENDING - 1).execute().data)
    if last:  # everything older than the MAX_PENDING-th goes, however much that is
        client.table(SIGN_INS).delete().lt("created_at", last[0]["created_at"]).execute()
    return raw


def oauth_take(raw: str | None) -> Pending | None:
    """This attempt, used once; None when unknown or older than OAUTH_TTL."""
    if not raw or not isinstance(raw, str):
        return None
    # One statement, so that of two callbacks at the same moment only one gets it.
    rows = system_client().table(SIGN_INS).delete().eq("id_hash", _hash(raw)).execute().data
    if not rows or _now() - _at(rows[0]["created_at"]) >= OAUTH_TTL:
        return None
    rec = rows[0]
    return Pending(rec["state"], rec["verifier"], rec.get("purpose") or "login", rec.get("session_hash"),
                   rec.get("time_zone"))
