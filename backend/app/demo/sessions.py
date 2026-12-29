"""Per-visitor demo copies and per-visitor rate limits.

Each visitor sends a random id in the `X-Demo-Session` header (kept in their browser). The first request with a new id
gets a private copy of the seed; edits change only that copy. Copies live in this process's memory only:
- a copy idle for IDLE_SECONDS is dropped; at most MAX_SESSIONS are kept. When full, the least recently used copy
  goes first, but never one used in the last ACTIVE_SECONDS: then a new visitor is told the demo is busy instead;
- a request without a valid visitor id is refused (there is no shared fallback copy);
- "Reset demo" replaces the visitor's copy with a fresh one;
- a restart (or the host putting the service to sleep) clears every copy, and visitors simply get fresh seed data.
"""
from __future__ import annotations

import contextvars
import re
import threading
import time
from collections import OrderedDict
from datetime import datetime, timezone

from ..logic import today_local
from ..ratelimit import Limiter, client_ip  # noqa: F401  (re-exported for the demo middleware and tests)
from . import seed
from .store import DemoDB

IDLE_SECONDS = 60 * 60
MAX_SESSIONS = 500  # a fresh copy is about 230 KB, and request and field size limits keep it near that
ACTIVE_SECONDS = 5 * 60  # a copy used this recently is never evicted to make room
MAX_APPLICATIONS = 150  # a copy cannot grow without bound
SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")

_current: contextvars.ContextVar[DemoDB | None] = contextvars.ContextVar("demo_db", default=None)


def current_store() -> DemoDB:
    db = _current.get()
    if db is None:
        raise RuntimeError("No demo session for this request")
    return db


def use_store(db: DemoDB) -> contextvars.Token:
    return _current.set(db)


def release(token: contextvars.Token) -> None:
    _current.reset(token)


class PoolFull(Exception):
    """Every copy is in active use: a new visitor has to wait."""


class Pool:
    def __init__(self, idle: int = IDLE_SECONDS, cap: int = MAX_SESSIONS, clock=time.monotonic, active: int = ACTIVE_SECONDS):
        self.idle, self.cap, self.clock, self.active = idle, cap, clock, active
        self.sessions: OrderedDict[str, tuple[DemoDB, float]] = OrderedDict()
        self.lock = threading.Lock()
        self._base: tuple[str, DemoDB] | None = None

    def _fresh(self) -> DemoDB:
        day = today_local().isoformat()
        if self._base is None or self._base[0] != day:  # dates are relative to today: rebuild once a day
            self._base = (day, seed.build(today_local(), datetime.now(timezone.utc)))
        return self._base[1].clone()

    def warm(self) -> bool:
        """Readiness: today's seed is built (and cached, so the first visitor's copy is quick). Always True once it is."""
        with self.lock:
            self._fresh()
        return True

    def exists(self, sid: str) -> bool:
        with self.lock:
            return sid in self.sessions

    def get(self, sid: str) -> DemoDB:
        now = self.clock()
        with self.lock:
            for k in [k for k, (_, t) in self.sessions.items() if now - t > self.idle]:
                del self.sessions[k]
            if sid in self.sessions:
                db, _ = self.sessions.pop(sid)
            else:
                while len(self.sessions) >= self.cap:
                    oldest, (_, used) = next(iter(self.sessions.items()))
                    if now - used < self.active:
                        raise PoolFull()
                    del self.sessions[oldest]
                db = self._fresh()
            self.sessions[sid] = (db, now)
            return db

    def reset(self, sid: str) -> DemoDB:
        with self.lock:
            db = self._fresh()
            self.sessions.pop(sid, None)
            self.sessions[sid] = (db, self.clock())
            return db


# (rule name, method, path pattern, limit per visitor, window seconds)
RULES = [
    ("add", "POST", re.compile(r"^/applications/?$"), 15, 3600),
    ("sync", "POST", re.compile(r"^/sync/?$"), 6, 3600),
    ("reset", "POST", re.compile(r"^/demo/reset/?$"), 6, 3600),
    ("extract", "POST", re.compile(r"^/extract-job/?$"), 30, 3600),
    ("write", "PATCH", re.compile(r"^/applications/"), 120, 3600),
    ("resolve", "POST", re.compile(r"^/review/\d+/resolve/?$"), 60, 3600),
    ("bulk", "POST", re.compile(r"^/review/bulk/?$"), 30, 3600),
    ("disconnect", "POST", re.compile(r"^/gmail/disconnect/?$"), 20, 3600),
    ("connect", "POST", re.compile(r"^/gmail/connect/?$"), 20, 3600),
]
ALL_REQUESTS = ("all", 240, 60)          # per visitor, per minute
PER_IP = ("ip", 600, 60)                 # per address, per minute (many tabs / many visitor ids)
NEW_SESSIONS_PER_IP = ("new", 30, 3600)  # stops rotating visitor ids (and evicting others); fine for a shared office


def visitor_id(header: str | None) -> str | None:
    """The visitor's own random id, or None. There is no fallback id derived from the address: one would be
    guessable (and shared by everyone behind that address)."""
    if header and SESSION_RE.match(header):
        return header
    return None
