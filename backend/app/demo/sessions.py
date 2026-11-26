"""Per-visitor demo copies and per-visitor rate limits.

Each visitor sends a random id in the `X-Demo-Session` header (kept in their browser). The first request with a new id
gets a private copy of the seed; edits change only that copy. Copies live in this process's memory only:
- a copy idle for IDLE_SECONDS is dropped; at most MAX_SESSIONS are kept (the least recently used goes first);
- "Reset demo" replaces the visitor's copy with a fresh one;
- a restart (or the host putting the service to sleep) clears every copy, and visitors simply get fresh seed data.
"""
from __future__ import annotations

import contextvars
import hashlib
import re
import threading
import time
from collections import OrderedDict, deque
from datetime import datetime, timezone

from ..logic import today_local
from . import seed
from .store import DemoDB

IDLE_SECONDS = 60 * 60
MAX_SESSIONS = 200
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


class Pool:
    def __init__(self, idle: int = IDLE_SECONDS, cap: int = MAX_SESSIONS, clock=time.monotonic):
        self.idle, self.cap, self.clock = idle, cap, clock
        self.sessions: OrderedDict[str, tuple[DemoDB, float]] = OrderedDict()
        self.lock = threading.Lock()
        self._base: tuple[str, DemoDB] | None = None

    def _fresh(self) -> DemoDB:
        day = today_local().isoformat()
        if self._base is None or self._base[0] != day:  # dates are relative to today: rebuild once a day
            self._base = (day, seed.build(today_local(), datetime.now(timezone.utc)))
        return self._base[1].clone()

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
                db = self._fresh()
                while len(self.sessions) >= self.cap:
                    self.sessions.popitem(last=False)
            self.sessions[sid] = (db, now)
            return db

    def reset(self, sid: str) -> DemoDB:
        with self.lock:
            db = self._fresh()
            self.sessions.pop(sid, None)
            self.sessions[sid] = (db, self.clock())
            return db


class Limiter:
    """Sliding-window counters: (key, rule) -> recent hit times."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.hits: dict[tuple[str, str], deque] = {}
        self.lock = threading.Lock()

    def allow(self, key: str, rule: str, limit: int, window: float) -> float | None:
        """None when allowed (and counted); otherwise seconds until the next hit would be allowed."""
        now = self.clock()
        with self.lock:
            q = self.hits.setdefault((key, rule), deque())
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= limit:
                return max(1.0, window - (now - q[0]))
            q.append(now)
            if len(self.hits) > 50_000:  # keep memory bounded on a long-lived process
                for k in [k for k, v in self.hits.items() if not v or now - v[-1] > 3600][:25_000]:
                    del self.hits[k]
            return None


# (rule name, method, path pattern, limit per visitor, window seconds)
RULES = [
    ("add", "POST", re.compile(r"^/applications/?$"), 15, 3600),
    ("sync", "POST", re.compile(r"^/sync/?$"), 6, 3600),
    ("reset", "POST", re.compile(r"^/demo/reset/?$"), 6, 3600),
    ("extract", "POST", re.compile(r"^/extract-job/?$"), 30, 3600),
    ("write", "PATCH", re.compile(r"^/applications/"), 120, 3600),
    ("resolve", "POST", re.compile(r"^/review/\d+/resolve/?$"), 60, 3600),
]
ALL_REQUESTS = ("all", 240, 60)          # per visitor, per minute
PER_IP = ("ip", 600, 60)                 # per address, per minute (many tabs / many visitor ids)
NEW_SESSIONS_PER_IP = ("new", 100, 3600)  # stops rotating visitor ids; roomy enough for a shared office connection


def client_ip(headers, peer: str | None) -> str:
    """The address the host's proxy saw. Render appends the client address as the LAST X-Forwarded-For entry."""
    xff = headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[-1].strip()
    return peer or "unknown"


def visitor_id(header: str | None, ip: str) -> str:
    if header and SESSION_RE.match(header):
        return header
    return "ip-" + hashlib.sha256(ip.encode()).hexdigest()[:24]
