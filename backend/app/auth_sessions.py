"""Server-side sign-in sessions and pending Google logins, kept in sync_state.

The signed cookie holds only a random id. The record it points to (email, name, picture, when it was created and last
used) lives in the database under a SHA-256 hash of that id, so:
- logging out deletes the record, and a copy of the old cookie stops working (within CACHE_SECONDS on other
  processes; immediately on this one);
- a session ends ABSOLUTE_DAYS after sign-in however often it is used, or after IDLE_DAYS without use;
- the cookie itself reveals nothing (no e-mail, no name, no PKCE verifier);
- deleting the `auth_sessions` row in sync_state signs every device out.
"""
from __future__ import annotations

import hashlib
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, NamedTuple

from . import state_repo
from .db import get_client

KEY = "auth_sessions"
OAUTH_KEY = "oauth_pending"
ABSOLUTE_DAYS = 30
IDLE_DAYS = 14
TOUCH_EVERY = timedelta(hours=1)  # how often "last used" is written back
MAX_SESSIONS = 10
OAUTH_TTL = timedelta(minutes=10)
CACHE_SECONDS = 30

_lock = threading.Lock()
_cache: dict[str, tuple[dict[str, Any] | None, float]] = {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _iso(d: datetime) -> str:
    return d.isoformat()


def _at(s: str) -> datetime:
    return datetime.fromisoformat(s)


def _alive(rec: dict[str, Any], now: datetime) -> bool:
    return now - _at(rec["created"]) < timedelta(days=ABSOLUTE_DAYS) and now - _at(rec["seen"]) < timedelta(days=IDLE_DAYS)


def _load(client) -> dict[str, dict[str, Any]]:
    return dict((state_repo.get_state(client, KEY) or {}).get("sessions") or {})


def _save(client, sessions: dict[str, dict[str, Any]]) -> None:
    state_repo.set_state(client, KEY, {"v": 1, "sessions": sessions})


def create(email: str, name: str | None, picture: str | None) -> str:
    """Start a session; returns the raw id for the cookie."""
    raw = secrets.token_urlsafe(32)
    now = _now()
    client = get_client()
    with _lock:
        sessions = {k: v for k, v in _load(client).items() if _alive(v, now)}
        sessions[_hash(raw)] = {"email": email, "name": name, "picture": picture, "created": _iso(now), "seen": _iso(now)}
        if len(sessions) > MAX_SESSIONS:  # keep the newest devices
            sessions = dict(sorted(sessions.items(), key=lambda kv: kv[1]["created"])[-MAX_SESSIONS:])
        _save(client, sessions)
        _cache.clear()
    return raw


def lookup(raw: str | None) -> dict[str, Any] | None:
    """The live session record for a cookie id, or None."""
    if not raw or not isinstance(raw, str):
        return None
    h, mono = _hash(raw), time.monotonic()
    hit = _cache.get(h)
    if hit and mono - hit[1] < CACHE_SECONDS:
        return hit[0]
    now = _now()
    client = get_client()
    with _lock:
        sessions = _load(client)
        rec = sessions.get(h)
        if rec and not _alive(rec, now):
            rec = None
        if rec and now - _at(rec["seen"]) > TOUCH_EVERY:
            rec = {**rec, "seen": _iso(now)}
            sessions[h] = rec
            _save(client, {k: v for k, v in sessions.items() if _alive(v, now)})
        _cache[h] = (rec, mono)
    return rec


def revoke(raw: str | None) -> None:
    if not raw or not isinstance(raw, str):
        return
    client = get_client()
    with _lock:
        sessions = _load(client)
        if sessions.pop(_hash(raw), None) is not None:
            _save(client, sessions)
        _cache.pop(_hash(raw), None)


# ---- a Google login in progress (state + PKCE verifier stay on the server) -----------------------------------------


class Pending(NamedTuple):
    state: str
    verifier: str
    purpose: str  # "login" or "connect" (Gmail): kept here, never taken from the browser
    session: str | None  # for "connect": the hash of the session that started it


def same_session(raw: str | None, hashed: str | None) -> bool:
    return bool(hashed) and isinstance(raw, str) and _hash(raw) == hashed


def oauth_begin(state: str, verifier: str, purpose: str = "login", session: str | None = None) -> str:
    raw = secrets.token_urlsafe(32)
    now = _now()
    client = get_client()
    with _lock:
        items = {k: v for k, v in ((state_repo.get_state(client, OAUTH_KEY) or {}).get("items") or {}).items()
                 if now - _at(v["created"]) < OAUTH_TTL}
        items[_hash(raw)] = {"state": state, "verifier": verifier, "created": _iso(now), "purpose": purpose,
                             "session": _hash(session) if session else None}
        state_repo.set_state(client, OAUTH_KEY, {"items": dict(list(items.items())[-20:])})
    return raw


def oauth_take(raw: str | None) -> Pending | None:
    """This attempt, used once; None when unknown or older than OAUTH_TTL."""
    if not raw or not isinstance(raw, str):
        return None
    now = _now()
    client = get_client()
    with _lock:
        items = dict(((state_repo.get_state(client, OAUTH_KEY) or {}).get("items") or {}))
        rec = items.pop(_hash(raw), None)
        if rec is not None:
            state_repo.set_state(client, OAUTH_KEY, {"items": items})
    if rec is None or now - _at(rec["created"]) >= OAUTH_TTL:
        return None
    return Pending(rec["state"], rec["verifier"], rec.get("purpose") or "login", rec.get("session"))
