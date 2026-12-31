"""Shared by tests/test_disconnect_*.py: the real app over an in-memory database, with a fake Google underneath it.

What is real: `create_app`, its middleware, cookies and sessions, every router, the sync in its background thread, the token encryption, the
OAuth library with state and PKCE. What is not: everything that would leave the process. All HTTP the app does through `requests` (the token
endpoint, refreshing, revoking, Gemini) ends in one function, `Google.http`; the Gmail client is `Google.gmail`; any other connection fails
the test.

The fake Google keeps ONE permission per account, as the real one does: withdrawing any of its tokens ends all of them. So a flow that
withdraws too much breaks the working connection, and a test sees it.

Moments are chosen with `Hold`s, never with sleeps: a hold stops the thread that reaches a point until the test lets it go.
"""
import base64
import copy
import hashlib
import importlib
import json
import logging
import pkgutil
import re
import socket
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, parse_qsl, urlparse
from zoneinfo import ZoneInfo

import pytest
import requests
from fastapi.testclient import TestClient
from google.auth.exceptions import RefreshError
from google.oauth2 import id_token
from googleapiclient.errors import HttpError
from people_db import OWNER_ID, PeopleQuery, refuse
from phase1_support import FIX, OWNER, MemDB, tracked
from test_sync import gmail_verdict

import app
from app import ai, auth_sessions, config, crypto, gmail, sync, sync_job
from app import db as dbmod
from app.ai_limiter import Limiter as AiLimiter
from app.ratelimit import Limiter

STRANGER = "someone.else@mail.example"
FRONT = "http://localhost:3000"
SESSION_SECRET = "Zq8v-3kLp_9TrW2xYbN7cM4dHs6Gf1Ja0EuRiOoPtQwV"
TOKEN_KEY = "Lm5Kd-8Rt_2WqZ9vXcB3nH7yGf4Js1Pa6EoUiTrYeQwP"

GMAIL = "https://www.googleapis.com/auth/gmail.readonly"
IDENTITY = {"openid", "https://www.googleapis.com/auth/userinfo.email", "https://www.googleapis.com/auth/userinfo.profile"}

TOKEN, CONNECTION, CAUGHT_UP = "gmail_refresh_token", "gmail_connection", "gmail_caught_up"
CURSOR, ERROR, AWAY = "last_sync_at", "last_sync_error", "away_digest"

DUBAI = ZoneInfo("Asia/Dubai")
DAY0 = datetime(2026, 12, 29, 8, 0, tzinfo=timezone.utc)  # a Tuesday, noon in Dubai
PATIENCE = 20.0  # how long a test waits for something that must happen; never how long it takes

_THIS_PROCESS = {"127.0.0.1", "::1", "localhost"}
_real_datetime, _real_connect = datetime, socket.socket.connect


# ---- moments ---------------------------------------------------------------------------------------------------------


class Hold:
    """A point where a thread stops until the test lets it go."""

    def __init__(self):
        self._arrived, self._free = threading.Event(), threading.Event()

    def stop_here(self):
        self._arrived.set()
        assert self._free.wait(PATIENCE), "a held call was never released"

    def wait(self):
        assert self._arrived.wait(PATIENCE), "the code never reached the point the test waits for"
        return self

    @property
    def reached(self):
        return self._arrived.is_set()

    def release(self):
        self._free.set()


class Clock:
    def __init__(self, now=DAY0):
        self.now = now

    @property
    def day(self):
        return self.now.astimezone(DUBAI).date().isoformat()

    def install(self, mp):
        """Every module of the app, and the database in memory, reads this clock through its own name `datetime`."""
        clock = self

        class _Any(type):
            def __instancecheck__(cls, other):
                return isinstance(other, _real_datetime)

        class Frozen(_real_datetime, metaclass=_Any):
            @classmethod
            def now(cls, tz=None):
                return clock.now.astimezone(tz) if tz else clock.now.replace(tzinfo=None)

        for name, module in list(sys.modules.items()):
            if (name.startswith("app.") or name == "people_db") and getattr(module, "datetime", None) is _real_datetime:
                mp.setattr(module, "datetime", Frozen)


# ---- the database ----------------------------------------------------------------------------------------------------


class _Watched(PeopleQuery):
    def execute(self):
        write = self.op != "select"
        st = SimpleNamespace(table=self.name, op=self.op, payload=copy.deepcopy(self.payload), cols=self.cols, count=self.count_mode)
        self.db.pass_by("before", st)
        with self.db.lock:
            res = super().execute()
            if write:
                self.db.statements.append(st)
        self.db.pass_by("after", st)
        return res


def rows_of(st):
    return st.payload if isinstance(st.payload, list) else [st.payload or {}]


def writes(table, **match):
    """A test for one statement: does it write to `table` a row holding these values?"""
    def ok(st):
        return st.op != "select" and st.table == table and any(all(r.get(k) == v for k, v in match.items()) for r in rows_of(st))
    return ok


def writes_state(key):
    return writes("sync_state", key=key)


class WatchedDB(MemDB):
    """The live schema's constraints (MemDB), a log of every write statement, and holds before or after a chosen one."""

    def __init__(self, apps=()):
        super().__init__(apps)
        self.statements, self._holds, self._refusals = [], [], []

    def table(self, name):
        super().table(name)
        return _Watched(self, name)

    def pass_by(self, when, st):
        if when == "before" and any(match(st) for match in self._refusals):
            refuse("refused by the test", "57014")
        for h in list(self._holds):
            if h["when"] == when and h["match"](st):
                h["left"] -= 1
                if h["left"] == 0:
                    h["hold"].stop_here()

    def hold(self, when, match, nth=1):
        h = Hold()
        self._holds.append({"when": when, "match": match, "left": nth, "hold": h})
        return h

    def refuse(self, match):
        self._refusals.append(match)

    def allow_all(self):
        self._refusals.clear()

    def let_go(self):
        for h in self._holds:
            h["hold"].release()

    # -- sync_state
    def state_row(self, key):
        return copy.deepcopy(next((r for r in self.tables["sync_state"] if r["key"] == key), None))

    def state(self, key):
        return (self.state_row(key) or {}).get("value")

    def put_state(self, key, value):
        with self.lock:
            self.tables["sync_state"] = [r for r in self.tables["sync_state"] if r["key"] != key]
            self.tables["sync_state"].append({"user_id": OWNER_ID, "key": key, "value": copy.deepcopy(value), "updated_at": "2026-12-01T00:00:00+00:00"})

    def drop_state(self, key):
        self.tables["sync_state"] = [r for r in self.tables["sync_state"] if r["key"] != key]

    # -- everything
    def everything(self):
        with self.lock:
            return copy.deepcopy(self.tables)

    def gmail_rows(self):
        """The token and the connection record, with their timestamps: for "byte for byte as they were"."""
        return json.dumps([self.state_row(TOKEN), self.state_row(CONNECTION)], sort_keys=True)


# ---- Google ----------------------------------------------------------------------------------------------------------


def mail(mid, frm, subject, text, *, at, thread=None, html=None, labels=("INBOX",), to=f"Alex Morgan <{OWNER}>", files=(), auth="pass"):
    return dict(id=mid, thread=thread or f"t-{mid}", frm=frm, subject=subject, text=text, html=html, labels=list(labels), to=to, files=files,
                auth=gmail_verdict(frm, auth), at=at if isinstance(at, _real_datetime) else _real_datetime.fromisoformat(at))


def _raw(m):
    def part(mime, body):
        return {"mimeType": mime, "body": {"data": base64.urlsafe_b64encode(body.encode()).decode().rstrip("=")}}

    parts = [part(mime, body) for mime, body in (("text/plain", m["text"]), ("text/html", m["html"])) if body]
    parts += [{"mimeType": "application/pdf", "filename": f, "body": {"attachmentId": "a1"}} for f in m["files"]]
    headers = {"From": m["frm"], "To": m["to"], "Subject": m["subject"], "Authentication-Results": m["auth"]}
    return {"id": m["id"], "threadId": m["thread"], "labelIds": list(m["labels"]), "internalDate": str(int(m["at"].timestamp() * 1000)),
            "snippet": " ".join((m["text"] or "").split())[:180],
            "payload": {"mimeType": "multipart/mixed", "headers": [{"name": k, "value": v} for k, v in headers.items()], "parts": parts}}


def _answer(status, body, url="https://oauth2.googleapis.com/"):
    r = requests.Response()
    r.status_code, r.url, r.encoding = status, url, "utf-8"
    r._content = body if isinstance(body, bytes) else json.dumps(body).encode()
    r.headers["Content-Type"] = "application/json"
    r.request = SimpleNamespace(url=url, headers={}, body="")
    return r


def _refused(status, code, message, **detail):
    return status, {"error": {"code": status, "message": message, "status": code, "details": [detail] if detail else []}}


# What Google answers for a key that does not work. Some of its messages quote the key.
AI_TROUBLE = {
    "good": lambda key: None,
    "wrong": lambda key: _refused(400, "INVALID_ARGUMENT", "API key not valid. Please pass a valid API key.", reason="API_KEY_INVALID"),
    "expired": lambda key: _refused(400, "INVALID_ARGUMENT", "API key expired. Please renew the API key.", reason="API_KEY_INVALID"),
    "suspended": lambda key: _refused(403, "PERMISSION_DENIED", f"Permission denied: Consumer 'api_key:{key}' has been suspended.", reason="CONSUMER_SUSPENDED"),
    "unknown": lambda key: _refused(401, "UNAUTHENTICATED", f"Request had invalid authentication credentials: {key}"),
    "used_up": lambda key: _refused(429, "RESOURCE_EXHAUSTED", f"You exceeded your current quota for {key}, please check your plan and billing details."),
    "down": lambda key: requests.ConnectionError(f"no route to generativelanguage.googleapis.com with {key}"),
    "slow": lambda key: requests.Timeout(f"no answer in time to a request with {key}"),
    "overloaded": lambda key: _refused(503, "UNAVAILABLE", "The model is overloaded. Please try again later."),
}


class Google:
    """Consent screens, the token endpoint, the revoke address, Gemini and the mailbox, all invented."""

    def __init__(self, clock):
        self.clock = clock
        self.calls = []  # every call that reached Google: (what, detail)
        self.mails = {}
        self.accounts = {}  # address -> its live tokens. One permission: withdrawing one token ends them all
        self.codes, self.identities = {}, {}
        self.scope_form = "string"  # how the token answer names the granted scopes: "string", "list" or None (not at all)
        self.refresh_tokens = None  # None: as Google does (offline access only); True / False: always / never
        self.revoke_answer = None  # None: as Google does; (status, body) or an exception: this instead
        self.exchange_answer = None
        self.down = False  # Google cannot be reached at all
        self.rate_limited = False  # Gmail refuses with 429 to give whole mails. A set of addresses: to these accounts only
        self.in_flight = False  # True: an answer already under way still arrives after the permission was withdrawn
        self.gemini = None  # the text of the AI's answer; None: asking fails the test
        self.ai_keys = {}  # Gemini key -> what Google thinks of it: a key of AI_TROUBLE. Any other key is a good one
        self.key_owner = {}  # Gemini key -> the address of the person it belongs to, for `hold(..., who=)`
        self.ai_calls = []  # (key, the whole request as text) of every call to Gemini, the refused ones too
        self.n, self._holds, self.lock = 0, [], threading.RLock()
        self.boxes = {}  # address -> a mailbox of its own; anybody without one reads `mails`
        self.profiles = {}  # address -> what Google says about the account, over the usual answer
        self.failing = {}  # address -> the exception Gmail raises for this account only
        self.who = []  # (what, address) of every call that is made for one account

    # -- bookkeeping
    def _new(self, kind):
        with self.lock:
            self.n += 1
            return f"{kind}-{self.n:03d}-k3ptS3cretAtGoogle"

    def issue(self, email, kind="refresh"):
        """A live token of this account, as if permission had been given earlier."""
        t = self._new(kind)
        self.accounts.setdefault(email.lower(), set()).add(t)
        return t

    def owner_of(self, token):
        return next((a for a, tokens in self.accounts.items() if token in tokens), None)

    def end_permission(self, email):
        self.accounts[email.lower()] = set()

    def hold(self, what, nth=1, who=None):
        """`who`: only calls made for this address count."""
        h = Hold()
        self._holds.append({"what": what, "left": nth, "hold": h, "who": who and who.lower()})
        return h

    def let_go(self):
        for h in self._holds:
            h["hold"].release()

    def reached(self, what, detail=None, who=None):
        self.calls.append((what, detail))
        self.who.append((what, who))
        for h in list(self._holds):
            if h["what"] == what and h["who"] in (None, who):
                h["left"] -= 1
                if h["left"] == 0:
                    h["hold"].stop_here()

    def asked(self, what):
        return [d for w, d in self.calls if w == what]

    def box(self, email):
        return self.boxes.get((email or "").lower(), self.mails)

    def profile(self, email):
        """The identity of an account. `sub` is Google's own number for it: the same however the address is written."""
        number = str(int(hashlib.sha256(email.lower().encode()).hexdigest()[:15], 16)).rjust(21, "1")
        return {"sub": number, "name": "Alex Morgan", "picture": "https://pictures.example/alex.png", **self.profiles.get(email.lower(), {})}

    # -- the consent screen, in the person's browser
    def consent(self, url, email=OWNER, *, verified=True, untick=(), also=()):
        """The person signs in as `email` and accepts, except the scopes in `untick`. Returns the callback's parameters."""
        q = dict(parse_qsl(urlparse(url).query))
        assert q["response_type"] == "code" and q["client_id"] == "test-client" and q["code_challenge_method"] == "S256", q
        code = self._new("code")
        self.codes[code] = SimpleNamespace(q=q, email=email, verified=verified, scopes=[s for s in q["scope"].split() if s not in untick] + list(also))
        return {"state": q["state"], "code": code}

    # -- everything the app sends with `requests`
    def http(self, method, url, **kw):
        method, where, data = method.upper(), url.split("?")[0], kw.get("data")
        if isinstance(data, (bytes, str)):
            text = data.decode() if isinstance(data, bytes) else data
            data = json.loads(text) if text.lstrip().startswith("{") else dict(parse_qsl(text))
        if method == "POST" and where == "https://oauth2.googleapis.com/token":
            return self._exchange(data) if data["grant_type"] == "authorization_code" else self._refresh(data)
        if where == "https://oauth2.googleapis.com/revoke":
            return self._revoke(method, url, data or {}, kw)
        if method == "POST" and where.startswith("https://generativelanguage.googleapis.com/"):
            return self._gemini(data, url, {k.lower(): v for k, v in (kw.get("headers") or {}).items()}.get("x-goog-api-key"))
        raise AssertionError(f"the app called {method} {where}")

    def _exchange(self, data):
        self.reached("exchange", data)
        if isinstance(self.exchange_answer, Exception):
            raise self.exchange_answer
        if self.exchange_answer:
            return _answer(*self.exchange_answer)
        got = self.codes.pop(data["code"], None)  # a code works once
        challenge = base64.urlsafe_b64encode(hashlib.sha256(data.get("code_verifier", "").encode()).digest()).decode().rstrip("=")
        if got is None or got.q["code_challenge"] != challenge or got.q["redirect_uri"] != data["redirect_uri"]:
            return _answer(400, {"error": "invalid_grant", "error_description": "Bad Request"})
        body = {"access_token": self.issue(got.email, "access"), "expires_in": 3599, "token_type": "Bearer", "id_token": self._new("identity")}
        self.identities[body["id_token"]] = {"aud": got.q["client_id"], "email": got.email, "email_verified": got.verified, **self.profile(got.email)}
        if self.scope_form:
            body["scope"] = " ".join(got.scopes) if self.scope_form == "string" else got.scopes
        offline = got.q.get("access_type") == "offline"
        if self.refresh_tokens or (self.refresh_tokens is None and offline):
            body["refresh_token"] = self.issue(got.email)
        return _answer(200, body)

    def verify(self, token, _request, audience=None, **_kw):
        claims = self.identities[token]
        if claims["aud"] != audience:
            raise ValueError("Token has wrong audience")
        return dict(claims)

    def _refresh(self, data):
        before = self.owner_of(data["refresh_token"])
        self.reached("refresh", who=before)
        if self.down:
            raise requests.ConnectionError("no route to Google")
        email = before if self.in_flight else self.owner_of(data["refresh_token"])
        if email is None:
            return _answer(400, {"error": "invalid_grant", "error_description": "Token has been expired or revoked."})
        return _answer(200, {"access_token": self.issue(email, "access"), "expires_in": 3599, "scope": GMAIL, "token_type": "Bearer"})

    def _revoke(self, method, url, data, kw):
        assert method == "POST" and url == "https://oauth2.googleapis.com/revoke", "a token in an address ends up in logs"
        self.reached("revoke", data.get("token"), who=self.owner_of(data.get("token")))
        assert kw.get("timeout") == 10, "a Google that never answers must not hang the disconnect"
        if isinstance(self.revoke_answer, Exception):
            raise self.revoke_answer
        if self.revoke_answer:
            return _answer(*self.revoke_answer)
        email = self.owner_of(data["token"])
        if email is None:
            return _answer(400, {"error": "invalid_token", "error_description": "Token expired or revoked"})
        self.end_permission(email)
        return _answer(200, {})

    def _gemini(self, data, url, key):
        assert key and key not in url and "key=" not in url, "a key in an address ends up in logs"
        self.reached("gemini", json.dumps(data), who=self.key_owner.get(key))
        self.ai_calls.append((key, json.dumps(data, ensure_ascii=False)))
        trouble = AI_TROUBLE[self.ai_keys[key]](key) if key in self.ai_keys else None
        if isinstance(trouble, Exception):
            raise trouble
        if trouble:
            return _answer(*trouble)
        assert self.gemini is not None, "the AI was asked"
        return _answer(200, {"candidates": [{"content": {"parts": [{"text": self.gemini}]}}],
                             "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 20}})

    # -- the mailbox
    def add(self, *mails):
        for m in mails:
            self.mails[m["id"]] = m

    def build(self, name, version, credentials=None, **_kw):
        assert (name, version) == ("gmail", "v1")
        return _Service(self, credentials)


class _Request:
    def __init__(self, run, **about):
        self.execute, self.about = (lambda **_kw: run()), about


class _Service:
    """The Gmail client the app builds from its credentials. A withdrawn permission shows itself as it does for real: Gmail answers 401,
    the client tries to refresh, and that raises."""

    def __init__(self, google, creds):
        self.g, self.creds = google, creds

    def _reach(self, what, detail=None):
        before = self.g.owner_of(self.creds.token)
        self.g.reached(what, detail, who=before)
        email = before if self.g.in_flight else self.g.owner_of(self.creds.token)
        if email is None:
            raise RefreshError("invalid_grant: Token has been expired or revoked.", {"error": "invalid_grant"})
        if email in self.g.failing:
            raise self.g.failing[email]
        return email

    def users(self):
        return self

    messages = history = users

    def getProfile(self, userId):
        def run():
            email = self._reach("profile")
            n = len(self.g.box(email))
            return {"emailAddress": email, "messagesTotal": n, "threadsTotal": n, "historyId": str(1000 + n)}
        return _Request(run)

    def list(self, userId="me", q=None, **kw):
        if "startHistoryId" in kw:
            def gone():
                self._reach("history", kw["startHistoryId"])
                raise HttpError(SimpleNamespace(status=404, reason="Not Found"), b'{"error": {"code": 404, "message": "Requested entity was not found."}}')
            return _Request(gone)  # Gmail keeps its change history for about a week

        def run():
            box = self.g.box(self._reach("list", q))
            after = int(re.search(r"after:(\d+)", q).group(1))
            sent_only = "in:sent" in q and "-in:sent" not in q
            found = [m for m in box.values() if m["at"].timestamp() >= after and (not sent_only or "SENT" in m["labels"])]
            return {"messages": [{"id": m["id"], "threadId": m["thread"]} for m in sorted(found, key=lambda m: m["at"], reverse=True)]}
        return _Request(run)

    def get(self, userId, id, format="full", **_kw):
        def run():
            return _raw(self.g.box(self._reach("get", id))[id])
        return _Request(run, id=id, format=format)

    def new_batch_http_request(self, callback):
        return _Batch(self, callback)


class _Batch:
    def __init__(self, svc, callback):
        self.svc, self.callback, self.items = svc, callback, []

    def add(self, request, request_id=None):
        self.items.append((request_id, request))

    def execute(self, **_kw):
        ids, form = [r.about["id"] for _, r in self.items], self.items[0][1].about["format"]
        email = self.svc._reach("fetch" if form == "full" else "headers", ids)
        box, limited = self.svc.g.box(email), self.svc.g.rate_limited
        for (rid, _), mid in zip(self.items, ids):
            if (limited is True or limited and email in limited) and form == "full":
                self.callback(rid, None, HttpError(SimpleNamespace(status=429, reason="Too Many Requests"), b"{}"))
            elif mid in box:
                self.callback(rid, _raw(box[mid]), None)


# ---- a mailbox in which every mail does something else ------------------------------------------------------------------


def hours_ago(n, now=DAY0):
    return now - timedelta(hours=n)


def tracked_two():
    return [tracked(1, "Globex", threads=["t-globex"], applied="2026-12-20"),
            tracked(2, "Initech", threads=["t-initech"], applied="2026-12-21", platform="Direct Email", contact="jobs@initech.example")]


def confirmation(mid="m1", at=hours_ago(9)):  # adds an application: the application, the e-mail, the away line
    f = FIX["li_sent_1"]
    return mail(mid, f["sender"], f["subject"], f["text"], html=f["html"], at=at)


def rejection(mid="m2", at=hours_ago(8)):  # changes one: the application, the e-mail, the away line
    return mail(mid, "Globex HR <hr@globex.example>", "Your application",
                "Unfortunately we will not be moving forward with your application.", thread="t-globex", at=at)


def question(mid="m3", at=hours_ago(7), who="Omar Vale", domain="tidewell.example"):  # asks you: the e-mail, a review item, the away line; waits for the AI
    return mail(mid, f"{who} <{who.lower().replace(' ', '.')}@{domain}>", "Your application",
                "Hi Alex, thanks for the note about your application. Could you share a few more details about the work you did last year? Regards", at=at)


def unsure(mid="m4", at=hours_ago(6), thread="t-initech"):  # the e-mail only; waits for the AI
    return mail(mid, "Kim Lowe <kim@initech.example>", "Re: Application", "Hello Alex, a quick note about your application. We are still looking "
                "at it together with the team here.", thread=thread, at=at)


def four_mails():
    return [confirmation(), rejection(), question(), unsure()]


MAIL_TABLES = ("applications", "emails", "review_items", "activity_log")


def mail_results(tables):
    """What the mail did to the tracker: the four tables, and the away lines."""
    away = next((r["value"]["items"] for r in tables["sync_state"] if r["key"] == AWAY), [])
    return {**{t: tables[t] for t in MAIL_TABLES}, AWAY: away}


def results_after(apps, mails, clock):
    """What a sync over exactly these mails leaves behind, from the same start."""
    db, google = WatchedDB(apps), Google(clock)
    google.add(*mails)
    creds = SimpleNamespace(token=google.issue(OWNER, "access"))
    events = list(sync.run_sync(sync.SupabaseStore(db.mine), gmail.GmailSource(google.build("gmail", "v1", creds)), own_address=OWNER, asks=True, now=clock.now))
    assert events[-1]["type"] == "done" and not events[-1]["summary"]["errors"], events[-1]
    return mail_results(db.tables)


# ---- the whole thing -------------------------------------------------------------------------------------------------

_APP = None


def _import_all():
    for m in pkgutil.walk_packages(app.__path__, "app."):
        importlib.import_module(m.name)


def set_environment(mp, **over):
    """Every setting is given a value here, so no `.env` decides anything."""
    known = dict(SESSION_SECRET=SESSION_SECRET, TOKEN_ENCRYPTION_KEY=TOKEN_KEY, ALLOWED_EMAIL=OWNER, FRONTEND_URL=FRONT, GOOGLE_CLIENT_ID="test-client",
                 GOOGLE_CLIENT_SECRET="test-client-secret", GOOGLE_REDIRECT_URI="http://localhost:8000/auth/callback", AUTH_DISABLED="false",
                 DEMO_MODE="false", GHOSTED_AFTER_DAYS="21", FOLLOW_UP_AFTER_DAYS="7", GEMINI_RPM_LIMIT="8", GEMINI_RPD_LIMIT="200",
                 GEMINI_MODEL="gemini-test", GEMINI_THINKING_LEVEL="minimal")
    known.update(over)
    for name in config.Settings.model_fields:
        mp.setenv(name.upper(), known.get(name.upper(), ""))
    config.get_settings.cache_clear()


class World:
    """One person, their browser, the app, its database and Google."""

    def __init__(self, mp, db=None):
        global _APP
        self.mp = mp
        set_environment(mp)
        if _APP is None:
            _import_all()
            from app.main import create_app

            _APP = create_app()
        self.app, self.db, self.clock = _APP, WatchedDB() if db is None else db, Clock()
        self.google = Google(self.clock)
        self.app.state.auth_limits = Limiter()
        self.clock.install(mp)
        mp.setattr(dbmod, "_real_client", lambda: self.db)
        mp.setattr(requests.Session, "request", lambda _session, method, url, **kw: self.google.http(method, url, **kw))
        mp.setattr(id_token, "verify_oauth2_token", self.google.verify)
        mp.setattr(gmail, "build", self.google.build)
        mp.setattr(gmail, "time", _NoWaiting())
        mp.setattr(socket.socket, "connect", _this_process_only)
        self.reset_memory()
        self.http = self._tab = self.browser()
        self._tab.__enter__()  # one event loop for all its requests, not one for each: faster

    def reset_memory(self):
        """What the process remembers. Also what a restart of the server loses."""
        auth_sessions._cache.clear()
        sync_job.JOBS.jobs.clear()
        ai._limiters.clear()

    def browser(self, cookies=None, **headers):
        c = TestClient(self.app, follow_redirects=False, headers={"Origin": FRONT, **headers})
        for k, v in (cookies or {}).items():
            c.cookies.set(k, v)
        return c

    def same_browser(self):
        """A second tab: the same cookies, usable from another thread."""
        return self.browser(dict(self.http.cookies))

    def close(self):
        self.db.let_go()
        self.google.let_go()
        self.join_sync()
        self._tab.__exit__(None, None, None)
        config.get_settings.cache_clear()
        assert not sync.is_running(OWNER_ID), "a sync outlived its test"

    # -- what the tracker holds when a test begins
    def fill(self, *apps):
        self.db.fill(apps)
        return self

    # -- signing in and connecting
    def sign_in(self, email=OWNER, *, http=None, **consent):
        """The whole round trip. Returns where the browser ends up."""
        http = http or self.http
        r = http.get("/auth/login")
        assert r.status_code == 302, r.text
        return self.come_back(self.google.consent(r.headers["location"], email, **consent), http=http)

    def come_back(self, params, *, http=None):
        r = (http or self.http).get("/auth/callback", params=params)
        assert r.status_code == 302, r.text
        return r.headers["location"]

    def start_connect(self, http=None):
        r = (http or self.http).get("/auth/connect-gmail")
        assert r.status_code == 302, (r.status_code, r.text)
        return r.headers["location"]

    def connect(self, email=OWNER, **consent):
        """The whole round trip. Returns the result code the settings page gets."""
        return self.code(self.come_back(self.google.consent(self.start_connect(), email, **consent)))

    @staticmethod
    def code(location):
        at = urlparse(location)
        q = parse_qs(at.query)
        assert location.startswith(f"{FRONT}/settings?") and set(q) == {"gmail"}, location
        return q["gmail"][0]

    def cookie(self):
        return cookie_of(self.http)

    def signed_in(self, http=None):
        return (http or self.http).get("/auth/me").status_code == 200

    # -- states to start from
    def live(self, version=2, email=OWNER):
        """Today's live state: a token and no connection record. Signed in. Returns the token."""
        token = self.google.issue(email)
        secret = TOKEN_KEY if version == 2 else SESSION_SECRET
        self.db.put_state(TOKEN, {"v": version, "ciphertext": crypto.encrypt(token, secret, version)})
        self.sign_in()
        self.google.calls.clear()
        return token

    def connected(self):
        self.sign_in()
        assert self.connect() == "connected"
        self.google.calls.clear()
        return self

    def disconnected(self, **kw):
        self.connected()
        self.disconnect()
        self.google.calls.clear()
        return self

    def later(self, **delta):
        """Time passes. Sign-in sessions may have ended, so the person signs in again."""
        self.clock.now += timedelta(**delta)
        auth_sessions._cache.clear()
        assert self.sign_in() == f"{FRONT}/"
        return self

    # -- the API
    def get(self, path, http=None, **params):
        r = (http or self.http).get(path, params=params or None)
        assert r.status_code == 200, (path, r.status_code, r.text)
        return r.json()

    def post(self, path, body=None, status=200):
        r = self.http.post(path, json=body)
        assert r.status_code == status, (path, r.status_code, r.text)
        return r.json()

    def patch(self, code, **changes):
        r = self.http.patch(f"/applications/{code}", json={**changes, "expected_updated_at": self.db.apps[code]["updated_at"]})
        assert r.status_code == 200, r.text
        return r.json()

    def gmail(self):
        return self.get("/gmail/status")

    def disconnect(self, http=None):
        r = (http or self.http).post("/gmail/disconnect")
        assert r.status_code == 200, (r.status_code, r.text)
        return r.json()

    def token(self):
        """The refresh token as the app would open it, or None."""
        row = self.db.state(TOKEN)
        return crypto.open_token(row, config.get_settings()) if row else None

    # -- syncing
    @staticmethod
    def sync_threads():
        return [t for t in threading.enumerate() if t.name == "sync"]

    def join_sync(self):
        for t in self.sync_threads():
            t.join(PATIENCE)
            assert not t.is_alive(), "the sync never ended"

    def start_sync(self):
        out = self.post("/sync", status=202)
        assert out["started"] is True, out
        return out

    def sync(self):
        """One whole sync through the API. Returns GET /sync/status after it."""
        self.start_sync()
        self.join_sync()
        st = self.get("/sync/status")
        assert not st["syncing"]
        return st

    def clean_sync(self):
        st = self.sync()
        assert st["job"]["error"] is None and st["job"]["warning"] is None, st["job"]
        assert st["job"]["summary"]["errors"] == 0 and not st["job"]["summary"]["partial"], st["job"]
        return st

    def use_ai(self, classification="Recruiter Reply", confidence=0.9, summary="They ask when you could start.", rpm=8):
        """Gemini is configured and gives this answer. Its per-minute window runs on the test's own clock."""
        self.mp.setenv("GEMINI_API_KEY", "test-gemini-key")
        config.get_settings.cache_clear()
        self.google.gemini = json.dumps({"classification": classification, "confidence": confidence, "summary": summary, "action_needed": None,
                                         "interview_datetime": None})
        self.mp.setenv("GEMINI_RPM_LIMIT", str(rpm))
        config.get_settings.cache_clear()
        limiter = AiLimiter(rpm, 200, clock=lambda: self.clock.now.timestamp())
        ai._limiters[OWNER_ID] = limiter
        self.mp.setitem(ai.AiService.__init__.__kwdefaults__, "sleep", lambda s: time.sleep(0.01))
        return limiter

    # -- disconnecting while something else runs
    def disconnect_during(self, hold, *, answer_within=1.5):
        """Disconnect while the sync stands at `hold`, then let the sync go on. From the moment the disconnect is answered, not one
        write may reach the database. Returns (the answer, was it given while the sync still stood there, everything stored then)."""
        hold.wait()
        self.short_patience()
        out, tab = {}, self.same_browser()

        def run():
            r = tab.post("/gmail/disconnect")
            out["n"], out["db"], out["r"] = len(self.db.statements), self.db.everything(), r

        t = threading.Thread(target=run, name="disconnect")
        t.start()
        until(lambda: not t.is_alive() or (self.db.state(CONNECTION) or {}).get("disconnected_at"), "the disconnect was never written down")
        t.join(answer_within)  # it is written down: now it stops the sync
        early = not t.is_alive()
        hold.release()
        t.join(PATIENCE)
        assert not t.is_alive() and out["r"].status_code == 200, out.get("r") and out["r"].text
        self.join_sync()
        late = self.db.statements[out["n"]:]
        assert not late, f"written after the disconnect was answered: {[(s.table, s.op, s.payload) for s in late]}"
        assert self.db.everything() == out["db"]
        return out["r"].json(), early, out["db"]

    def short_patience(self):
        """The disconnect gives a running sync some seconds to end. Those seconds pass quickly here."""
        def quick(real):
            return lambda this, timeout=None: real(this, 0.2 if timeout and 2 < timeout <= 12 else timeout)

        for cls, name in ((threading.Condition, "wait"), (threading.Thread, "join")):
            if not hasattr(getattr(cls, name), "quick"):
                fast = quick(getattr(cls, name))
                fast.quick = True
                self.mp.setattr(cls, name, fast)

    def assert_calm(self, answer):
        """After a disconnect: the state, no error anywhere, no sync, and the token gone."""
        assert answer["state"] == "disconnected", answer
        assert not self.db.state(TOKEN) and self.db.state(CONNECTION)["disconnected_at"]
        assert not self.db.state(ERROR), "an error was recorded for a sync that was stopped on purpose"
        st = self.get("/sync/status")
        assert st["syncing"] is False and st["last_error"] is None and st["gmail"]["state"] == "disconnected", st
        if st["job"]:
            assert (st["job"]["running"], st["job"]["error"], st["job"]["warning"], st["job"]["summary"]) == (False, None, None, None), st["job"]
        return st


def until(ok, message):
    end = time.monotonic() + PATIENCE
    while not ok():
        assert time.monotonic() < end, message
        time.sleep(0.005)


class _NoWaiting:
    """The module `time` without its waiting, for Gmail's back-off."""

    def __getattr__(self, name):
        return getattr(time, name)

    @staticmethod
    def sleep(_seconds):
        return None


def _this_process_only(sock, address):
    """The event loop connects a socket pair to itself; anything else would be a real connection."""
    host = address[0] if isinstance(address, tuple) else address
    assert host in _THIS_PROCESS, f"a test tried to connect to {host}"
    return _real_connect(sock, address)


def cookie_of(http):
    raw = http.cookies.get("jt_session")
    if not raw:
        return {}
    data = raw.split(".")[0]
    return json.loads(base64.b64decode(data + "=" * (-len(data) % 4)))


def forged_cookie(payload):
    """A cookie signed with the server's own key: what a browser holds when the pieces come from two places."""
    from itsdangerous import TimestampSigner

    return TimestampSigner(SESSION_SECRET).sign(base64.b64encode(json.dumps(payload).encode())).decode()


def query(url):
    return dict(parse_qsl(urlparse(url).query))



@pytest.fixture
def logged():
    """What the app and its libraries log at INFO and above. (httpx is the test's own browser.)"""
    lines = []

    class Keep(logging.Handler):
        def emit(self, record):
            if not record.name.startswith(("httpx", "httpcore")):
                lines.append(self.format(record))

    keep, loggers = Keep(logging.INFO), [logging.getLogger(), logging.getLogger("jobtracker")]
    levels = [x.level for x in loggers]
    for x in loggers:
        x.addHandler(keep)
        x.setLevel(logging.INFO)
    yield lines
    for x, level in zip(loggers, levels):
        x.removeHandler(keep)
        x.setLevel(level)


@pytest.fixture
def world(monkeypatch):
    w = World(monkeypatch)
    yield w
    w.close()
