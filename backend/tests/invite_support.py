"""Shared by tests/test_invite_*.py: the app with a Google that also sends mail.

Written from prompts/09-invite-mail-and-branding.md and the contract of this branch, not from the code. Everything goes in through HTTP, and
everything the app does at Google ends in `SendingGoogle.http`, whichever library it uses: no name of a new module or function stands here.

What the fake Google adds to the one in disconnect_support.py:
- a token is good only for the scopes it was given for, as the real one: sending with the token of the Gmail connection is refused, and reading
  mail with the token of the sending address fails the test;
- POST .../messages/send keeps every letter that was handed over (`tries`) and every one that went out (`outbox`), and notes how the database
  stood at that moment.

The app catches many errors on purpose. So whatever must never happen is also written down in `wrong`, and the fixture looks there at the end.
"""
import base64
import html
import json
import re
import socket
import sys
import threading
import time
from collections import deque
from contextlib import contextmanager
from datetime import timedelta
from email import message_from_bytes, policy
from email.utils import getaddresses
from types import SimpleNamespace
from urllib.parse import parse_qs, parse_qsl, urlparse

import pytest
import requests
import urllib3
from google.auth import _exponential_backoff
from google.oauth2 import id_token

from accounts_support import ALEX, ANA, BEN, FRONT, Accounts, Memory, Postgres, limiters, needs_postgres
from app import gmail
from disconnect_support import GMAIL, IDENTITY, PATIENCE, Google, _answer, _NoWaiting, _real_connect, _THIS_PROCESS, until
from people_db import PeopleQuery, email_key

SEND = "https://www.googleapis.com/auth/gmail.send"
EMAIL = "https://www.googleapis.com/auth/userinfo.email"
SEND_SCOPES = {"openid", EMAIL, SEND}
SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
TOKEN_URL = "https://oauth2.googleapis.com/token"

SENDER = "post.box@mail.example"  # an account of its own: nobody on the list has it
NEW = "new.one@mail.example"
SENDER_ROW, MAIL_ROW = "invite_sender", "invite_mail"
REASONS = {"stopped", "unreachable", "refused", "limit", "too_soon", "address", None}
OFF = {"state": "off", "email": None, "connected_at": None, "also_used_by": None}
SUBJECT = "Sreehari invited you to ApplTrack"
FROM_NAME = "Sreehari Suresh (ApplTrack)"


# ---- what goes wrong at Google ---------------------------------------------------------------------------------------


def _pool():
    return urllib3.HTTPSConnectionPool("gmail.googleapis.com")


def no_route(*_a):
    """No connection was ever made: nothing can have been sent."""
    return requests.ConnectionError(urllib3.exceptions.MaxRetryError(_pool(), "/", urllib3.exceptions.NewConnectionError(_pool(), "Connection refused")))


def no_name(*_a):
    return requests.ConnectionError(urllib3.exceptions.MaxRetryError(_pool(), "/", urllib3.exceptions.NameResolutionError("gmail.googleapis.com", _pool(), socket.gaierror(11001, "no"))))


def connect_timeout(*_a):
    return requests.ConnectTimeout(urllib3.exceptions.MaxRetryError(_pool(), "/", urllib3.exceptions.ConnectTimeoutError(_pool(), "timed out")))


def read_timeout(*_a):
    """Handed over, and no answer came."""
    return requests.ReadTimeout("Read timed out. (read timeout=20)")


def cut_off(*_a):
    """The connection broke after the letter was handed over."""
    from http.client import RemoteDisconnected

    return requests.ConnectionError(urllib3.exceptions.ProtocolError("Connection aborted.", RemoteDisconnected("Remote end closed connection without response")))


def reset(*_a):
    return requests.ConnectionError(urllib3.exceptions.ProtocolError("Connection aborted.", ConnectionResetError(10054, "reset by peer")))


def half_an_answer(*_a):
    return requests.exceptions.ChunkedEncodingError("Connection broken: IncompleteRead(0 bytes read)")


def google_error(status, message, reason, name=None):
    """An error as the Gmail API words it. Some of its messages quote the address."""
    return status, {"error": {"code": status, "message": message, "errors": [{"message": message, "domain": "global", "reason": reason}], "status": name or "X"}}


NO_PERMISSION = (403, {"error": {"code": 403, "message": "Request had insufficient authentication scopes.", "status": "PERMISSION_DENIED",
                                 "errors": [{"message": "Insufficient Permission", "domain": "global", "reason": "insufficientPermissions"}],
                                 "details": [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "ACCESS_TOKEN_SCOPE_INSUFFICIENT",
                                              "domain": "googleapis.com"}]}})
WITHDRAWN = (400, {"error": "invalid_grant", "error_description": "Token has been expired or revoked."})


# ---- a letter as a mail program reads it -----------------------------------------------------------------------------


class Letter:
    def __init__(self, blob, account, kw):
        self.blob, self.account, self.kw = blob, account, kw
        self.msg = message_from_bytes(blob, policy=policy.default)
        self.raw = message_from_bytes(blob, policy=policy.compat32)  # the headers as they stand there

    def one(self, name):
        got = self.msg.get_all(name) or []
        assert len(got) == 1, f"{len(got)} headers {name}: {got}"
        return got[0]

    @property
    def to(self):
        """The one address it goes to, read by a strict reader and by a simple one: both must see the same."""
        found = self.one("To").addresses
        assert len(found) == 1, found
        address = f"{found[0].username}@{found[0].domain}"
        line = re.sub(r"\r?\n[ \t]", " ", str(self.raw["To"])).strip()
        simple = getaddresses([line])
        assert len(simple) == 1 and simple[0][1].replace('"', "") == address, f"two readers, two addresses: {line!r} and {address!r}"
        return address

    @property
    def sender(self):
        found = self.one("From").addresses
        assert len(found) == 1, found
        return found[0].display_name, f"{found[0].username}@{found[0].domain}"

    @property
    def subject(self):
        return str(self.one("Subject"))

    def headers(self):
        """Name -> value of everything but the address, the boundary and what is new in every letter."""
        out = {}
        for k, v in self.raw.items():
            k = k.lower()
            assert k not in out, f"two headers {k}"
            out[k] = re.sub(r'boundary="?[^";]+"?', "boundary", " ".join(str(v).split()))
        for k in ("to", "message-id", "date"):
            out.pop(k, None)
        return out

    def parts(self):
        return [p for p in self.msg.walk() if not p.is_multipart()]

    def part(self, kind):
        found = [p for p in self.parts() if p.get_content_type() == kind]
        assert len(found) == 1, f"{len(found)} parts {kind}"
        return found[0].get_content()

    @property
    def text(self):
        return self.part("text/plain").replace("\r\n", "\n")

    @property
    def html(self):
        return self.part("text/html")

    def shown(self):
        """The words of the HTML part, as somebody reads them."""
        body = re.sub(r"(?is)<(style|head|title)\b.*?</\1>|<!--.*?-->", " ", self.html)
        return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", body)).replace("\u00a0", " ").split())


# ---- Google ----------------------------------------------------------------------------------------------------------


class SendingGoogle(Google):
    def __init__(self, clock, world):
        super().__init__(clock)
        self.world = world
        self.wrong = []  # what must never happen: see the top
        self.scopes = {}  # token -> what it is good for. Without an entry: what the Gmail connection asks for
        self.used = []  # every code that was exchanged, or tried
        self.tries, self.outbox, self.seen = [], [], []
        self.send_answer = None  # None: it goes out. (status, body), an exception, or a function of the Letter that returns one of the three
        self.goes_out_anyway = False  # the letter goes out although the app gets an error
        self.refresh_answer = None  # the same for the refresh, for every token
        self.timeouts = {"refresh": [], "send": []}

    def never(self, what):
        self.wrong.append(what)
        raise AssertionError(what)

    # -- tokens with a purpose
    def good_for(self, token):
        return self.scopes.get(token, {*IDENTITY, GMAIL})

    def http(self, method, url, **kw):
        where = url.split("?")[0]
        low = url.lower()
        if "@" in low or "%40" in low:
            self.never(f"something like an address in the address of a request: {where}")
        for word in (*(t.lower() for live in self.accounts.values() for t in live), *(a for a in self.accounts if "@" in a)):
            if word in low:
                self.never(f"a secret or an address in the address of a request: {where}")
        if where.startswith("https://gmail.googleapis.com/") or "/upload/gmail/" in where:
            if method.upper() != "POST" or url != SEND_URL:
                self.never(f"the app called {method} {url}")
            return self._send(kw)
        if where == TOKEN_URL:
            data = kw.get("data")
            if isinstance(data, (bytes, str)):
                data = dict(parse_qsl(data.decode() if isinstance(data, bytes) else data))
            if data.get("grant_type") == "refresh_token" and SEND in self.good_for(data.get("refresh_token")):
                self.timeouts["refresh"].append(kw.get("timeout"))
        try:
            return super().http(method, url, **kw)
        except AssertionError as e:
            self.wrong.append(str(e))
            raise

    def _exchange(self, data):
        asked = self.codes.get(data["code"])
        self.used.append(data["code"])
        answer = super()._exchange(data)
        if answer.status_code == 200:
            body = answer.json()
            for k in ("access_token", "refresh_token"):
                if k in body:
                    self.scopes[body[k]] = set(asked.scopes)
        return answer

    def _refresh(self, data):
        token = data["refresh_token"]
        if self.refresh_answer is not None and SEND in self.good_for(token):
            self.reached("refresh", who=self.owner_of(token))
            return _say(self.refresh_answer)
        wanted = set((data.get("scope") or "").split())
        if wanted - self.good_for(token):
            self.reached("refresh", who=self.owner_of(token))
            return _answer(400, {"error": "invalid_scope", "error_description": "Bad Request"})
        answer = super()._refresh(data)
        if answer.status_code == 200:
            body = answer.json()
            self.scopes[body["access_token"]] = self.good_for(token)
            return _answer(200, {**body, "scope": " ".join(sorted(self.good_for(token)))})
        return answer

    def build(self, name, version, credentials=None, **kw):
        if GMAIL not in self.good_for(credentials.token):
            self.never("mail was to be read with the token of the sending address")
        return super().build(name, version, credentials=credentials, **kw)

    # -- sending
    def _send(self, kw):
        headers = {k.lower(): v for k, v in (kw.get("headers") or {}).items()}
        kind, _, token = headers.get("authorization", "").partition(" ")
        body = kw.get("json")
        if body is None:
            body = json.loads(kw.get("data") or "{}")
        if kind != "Bearer" or set(body) != {"raw"} or not re.fullmatch(r"[A-Za-z0-9_-]+=*", body["raw"]):
            self.never(f"not how Gmail wants a letter: {kind} {sorted(body)}")
        account = self.owner_of(token)
        letter = Letter(base64.urlsafe_b64decode(body["raw"] + "=" * (-len(body["raw"]) % 4)), account, kw)
        with self.lock:
            self.tries.append(letter)
            self.timeouts["send"].append(kw.get("timeout"))
            self.seen.append(self.world.as_it_stands(letter))
        self.reached("send", who=account)
        if self.owner_of(token) is None:
            return _answer(401, google_error(401, "Request had invalid authentication credentials.", "authError", "UNAUTHENTICATED")[1])
        if SEND not in self.good_for(token):
            self.never("a letter with a token that may not send")
        answer = self.send_answer(letter) if callable(self.send_answer) else self.send_answer
        if answer is None or self.goes_out_anyway:
            with self.lock:
                self.outbox.append(letter)
        return _say(answer) if answer is not None else _answer(200, {"id": "18c0", "threadId": "18c0", "labelIds": ["SENT"]})


def _say(answer):
    if isinstance(answer, Exception):
        raise answer
    return _answer(*answer)


# ---- the world -------------------------------------------------------------------------------------------------------


class _Tick:
    """The module `time` for the app, moved along with the test's own clock."""

    def __init__(self, clock):
        self.clock, self.start = clock, clock.now

    def _moved(self):
        return (self.clock.now - self.start).total_seconds()

    def time(self):
        return time.time() + self._moved()

    def monotonic(self):
        return time.monotonic() + self._moved()

    def __getattr__(self, name):
        return getattr(time, name)


class Invites(Accounts):
    """The app, its people, and a Google that sends."""

    def __init__(self, mp, place):
        super().__init__(mp, place)
        self.google = SendingGoogle(self.clock, self)
        mp.setattr(id_token, "verify_oauth2_token", self.google.verify)
        mp.setattr(gmail, "build", self.google.build)
        mp.setattr(_exponential_backoff, "time", _NoWaiting())
        mp.setattr(socket.socket, "connect", lambda sock, address: self._connect_here_only(sock, address))
        self.tick = _Tick(self.clock)
        for name, module in list(sys.modules.items()):
            if name.startswith("app.") and module is not gmail:
                for k, v in list(vars(module).items()):
                    if v is time:
                        mp.setattr(module, k, self.tick)
                    elif v is time.time or v is time.monotonic:
                        mp.setattr(module, k, getattr(self.tick, v.__name__))
        self.restart()

    def _connect_here_only(self, sock, address):
        host = address[0] if isinstance(address, tuple) else address
        if host not in _THIS_PROCESS:
            self.google.never(f"a connection to {host}")
        return _real_connect(sock, address)

    def close(self):
        super().close()
        assert not self.google.wrong, self.google.wrong

    def restart(self):
        """What a restart of the server loses: everything that is only in memory. New modules are not known here by name, so every container of a
        module is emptied that is not a constant (a name in small letters), also one inside an object."""
        self.finish_all()
        self.reset_memory()
        for name, module in list(sys.modules.items()):
            if not name.startswith("app.") or name.startswith("app.demo"):
                continue
            for k, v in list(vars(module).items()):
                if k.startswith("__") or k != k.lower():
                    continue
                if isinstance(v, (dict, list, set, deque)):
                    v.clear()
                elif type(v).__module__.startswith("app.") and hasattr(v, "__dict__") and not isinstance(v, type):
                    for inner in vars(v).values():
                        if isinstance(inner, (dict, list, set, deque)):
                            inner.clear()
        for limiter in limiters(self.app):
            limiter.clock = self.tick.monotonic

    def pass_time(self, **delta):
        self.clock.now += timedelta(**delta)

    def as_it_stands(self, letter):
        """The database at the moment a letter is handed over: the row of the person it goes to, and the notes about letters."""
        try:
            key = email_key(letter.to)
        except AssertionError:
            key = None  # the test that reads the letter says what is wrong with it
        row = next((u for u in self.place.rows("users") if u["email_key"] == key), None)
        return SimpleNamespace(person=row, notes=self.state(ALEX, MAIL_ROW))

    # -- the sending address
    def way_to_google(self, tab, path="/auth/connect-sending"):
        r = tab.http.get(path)
        assert r.status_code == 302, (r.status_code, r.text)
        return r.headers["location"]

    def sending(self, tab, address=SENDER, **consent):
        """The whole round trip. Returns the code the settings page gets."""
        return result_of(self.come_back(self.google.consent(self.way_to_google(tab), address, **consent), http=tab.http))

    def token_of_sender(self):
        """The refresh token of the sending address, as the app would open it, or None."""
        from app import config, crypto

        row = self.state(ALEX, SENDER_ROW)
        return crypto.open_token(row["token"], config.get_settings()) if row and row.get("token") else None

    # -- letters
    def sent(self):
        """Who got a letter, in order."""
        return [letter.to for letter in self.google.outbox]

    def tried(self):
        return len(self.google.tries)

    def invite(self, tab, address=NEW):
        return tab.post("/people", {"email": address}, status=201)

    def entry(self, tab, who):
        """Somebody's entry in the list, by id or address."""
        return next(p for p in tab.get("/people")["people"] if who in (p["id"], p["email"]))

    def again(self, tab, who, status=200):
        return tab.post(f"/people/{who}/invitation", status=status)

    # -- the database says no
    @contextmanager
    def database_refuses(self, match, after=0):
        """Statements on the state rows that `match(op, keys)` picks are refused, all but the first `after` ones. In memory only."""
        assert isinstance(self.place, Memory)
        real, hit = PeopleQuery.execute, []

        def execute(q):
            if q.name == "sync_state":
                keys = {r.get("key") for r in q._rows()} if q.op in ("insert", "upsert") else {r["key"] for r in q._match()}
                if match(q.op, keys):
                    hit.append(q.op)
                    if len(hit) > after:
                        from people_db import refuse

                        refuse(f"refused by the test: {q._rows() if q.op != 'select' else ''}", "57014")
            return real(q)
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(PeopleQuery, "execute", execute)
            yield hit


def writes_notes(op, keys):
    return op != "select" and MAIL_ROW in keys


def reads_sender(op, keys):
    return op == "select" and SENDER_ROW in keys


def result_of(location, name="sending"):
    at = urlparse(location)
    q = parse_qs(at.query)
    assert location.startswith(f"{FRONT}/settings?") and set(q) == {name}, location
    return q[name][0]


def together(*calls):
    """All at the same moment, each in a thread of its own. What they returned, in order."""
    start, out = threading.Barrier(len(calls)), {}

    def run(n):
        start.wait()
        out[n] = calls[n]()
    threads = [threading.Thread(target=run, args=(n,), daemon=True) for n in range(len(calls))]
    [t.start() for t in threads], [t.join(2 * PATIENCE) for t in threads]
    assert len(out) == len(calls), "a call never came back"
    return [out[n] for n in range(len(calls))]


def begin(call):
    """Start it in a thread. Returns a function that waits for it and gives what it returned."""
    out = []
    t = threading.Thread(target=lambda: out.append(call()), daemon=True)
    t.start()

    def wait():
        t.join(2 * PATIENCE)
        assert out, "a call never came back"
        return out[0]
    wait.over = lambda: not t.is_alive()
    return wait


def brief_moment(ok, seconds=0.5):
    """True as soon as it is so; False when it is still not so after a short while. For things that may or may not wait."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if ok():
            return True
        time.sleep(0.005)
    return ok()


@pytest.fixture(params=["memory", pytest.param("postgres", marks=needs_postgres)])
def v(request, monkeypatch):
    """Owner, Ana and Ben, all joined with Gmail connected. No sending address. `v.alex` is the owner's browser."""
    world = Invites(monkeypatch, Memory() if request.param == "memory" else Postgres.ready())
    try:
        world.move_in(ALEX, ANA, BEN)
        world.alex = world.enter(ALEX)
        world.google.calls.clear(), world.google.who.clear()
        yield world
    finally:
        world.close()


@pytest.fixture
def m(monkeypatch):
    """The same in memory only: for moments that are chosen inside the database, and for tests with many letters."""
    world = Invites(monkeypatch, Memory())
    try:
        world.move_in(ALEX, ANA, BEN)
        world.alex = world.enter(ALEX)
        world.google.calls.clear(), world.google.who.clear()
        yield world
    finally:
        world.close()


def ready(world, address=SENDER):
    """A sending address is connected."""
    assert world.sending(world.alex, address) == "connected"
    world.google.calls.clear(), world.google.who.clear()
    return world


@pytest.fixture
def on(v):
    return ready(v)


@pytest.fixture
def mon(m):
    return ready(m)


__all__ = [n for n in dir() if not n.startswith("_")]
