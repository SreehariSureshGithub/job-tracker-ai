"""Shared by tests/test_accounts_*.py: the real app with several invented people, over a throwaway Postgres or in memory.

Two places hold the data, and most tests run in both:
- `memory`: people_db.PeopleDB, everywhere;
- `postgres`: the repo's own migrations on a local Postgres, reached through a real PostgREST, as in production. Skipped unless
  APPLTRACK_TEST_PG (e.g. postgresql://postgres@127.0.0.1:54329/postgres) and APPLTRACK_TEST_POSTGREST (the program; it needs libpq on the
  PATH) are set.

The migrations run once: into a template database named after their contents. Each test process gets one copy and one PostgREST, and empties
the tables between tests. Everything it creates begins with `tst_`.

The three people have the same application codes, the same Gmail message and thread ids and the same companies. What differs is a word of
their own in every text, so one person's trace in another's answer is found by looking for that word.
"""
import atexit
import base64
import hashlib
import io
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlparse

import httpx
import psycopg
import pytest
from postgrest import SyncPostgrestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb

import recorded
from app import config, crypto, sync_job
from app.ratelimit import Limiter
from disconnect_support import FRONT, OWNER, TOKEN_KEY, World, mail, until
from people_db import OWNER_ID, PeopleDB, email_key

SERVER, POSTGREST = os.environ.get("APPLTRACK_TEST_PG"), os.environ.get("APPLTRACK_TEST_POSTGREST")
needs_postgres = pytest.mark.skipif(not (SERVER and POSTGREST), reason="set APPLTRACK_TEST_PG and APPLTRACK_TEST_POSTGREST to a local Postgres and PostgREST")
REPO = Path(__file__).resolve().parents[2]
MIGRATIONS, ROLLBACKS = REPO / "supabase" / "migrations", REPO / "supabase" / "rollbacks"
STEPS = ("accounts_step_1.sql", "accounts_step_2.sql", "_joining.sql")
PORTS = range(55140, 55200)


# ---- the people ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Someone:
    key: str
    id: str
    email: str
    name: str
    word: str  # in every text of theirs and nowhere else
    google_id: str
    base: int  # their rows with a number of their own start here
    role: str = "member"
    zone: str = "Asia/Dubai"

    @property
    def traces(self):
        """What must never be seen by anybody else, in lower case."""
        return [t.lower() for t in (self.word, self.id, self.email, self.name, self.google_id)]


ALEX = Someone("owner", OWNER_ID, OWNER, "Alex Morgan", "Quokkafern", "111100000000000000001", 1000, "owner")
ANA = Someone("ana", "0b0b0b0b-2222-4222-8222-000000000002", "ana.finch@mail.example", "Ana Finch", "Walrusmint", "222200000000000000002", 2000)
BEN = Someone("ben", "0c0c0c0c-3333-4333-8333-000000000003", "ben.marlow@mail.example", "Ben Marlow", "Heronslate", "333300000000000000003", 3000)
EVERYBODY = (ALEX, ANA, BEN)
MEMBERS = (ANA, BEN)
NOBODY = "0d0d0d0d-4444-4444-8444-000000000004"  # the id of no person at all
UNINVITED = "una.nvited@mail.example"

COMPANIES = ["Globex", "Initech", "Umbrella", "Soylent", "Hooli", "Tidewell", "Vandelay", "Wonka"]
# How many applications, mails and open questions each has: B has the least, so that everything beyond his own is somebody else's.
SIZES = {"owner": (8, 9, 4), "ana": (6, 7, 5), "ben": (3, 4, 2)}
STATUSES = {"owner": ["Rejected", "Under Review", "Offer", "Waiting for Reply"], "ana": ["Interview Scheduled", "Offer", "Rejected", "Moved to Next Stage"],
            "ben": ["Waiting for Reply", "Under Review", "Waiting for Reply"]}


def code(n):
    return f"APP-{n:03d}"


def mail_id(n):
    return f"m-{n}"


def belongings(p, now, *, gmail=True, rooted=True):
    """Everything the tables hold about one person. The same codes, ids and companies for everybody, their own word in every text."""
    apps, mails, questions = SIZES[p.key]
    w = p.word

    def ago(**kw):
        return (now - timedelta(**kw)).isoformat()

    def day(n):
        return (now - timedelta(days=n)).date().isoformat()

    out = {t: [] for t in recorded.PERSONAL}
    for n in range(1, apps + 1):
        status = STATUSES[p.key][(n - 1) % len(STATUSES[p.key])]
        out["applications"].append({
            "app_code": code(n), "date_applied": day(9 + n), "company": COMPANIES[n - 1], "role": f"Analyst {w}", "location": f"{w} City", "status": status,
            "platform": "Direct Email" if n % 2 else "LinkedIn", "job_ref": f"ref-{w}-{n}", "contact": f"hr@{w.lower()}.example", "last_update_date": day(8 + n),
            "latest_reply_summary": f"{w} wrote back", "notes": f"note of {w}", "gmail_thread_ids": [f"t-{n}"], "follow_up_count": p.base // 1000,
            "last_follow_up_date": None, "status_locked": False, "updated_by": "user", "created_at": ago(days=9 + n), "updated_at": ago(days=8 + n),
            "interview_at": (now + timedelta(days=n)).isoformat() if status == "Interview Scheduled" else None})
        for k, action in enumerate(("created", "updated")):
            changes = {"company": COMPANIES[n - 1], "notes": f"log {w}"} if action == "created" else {"status": {"from": "Waiting for Reply", "to": status},
                                                                                                   "notes": {"from": None, "to": f"log {w}"}}
            out["activity_log"].append({"id": p.base + 10 * n + k, "app_code": code(n), "actor": "app", "action": action, "changes": changes,
                                        "created_at": ago(days=8 + n, hours=-k)})
    for n in range(1, mails + 1):
        linked = n <= apps
        out["emails"].append({
            "gmail_message_id": mail_id(n), "gmail_thread_id": f"t-{n}", "app_code": code(n) if linked else None, "received_at": ago(days=n, hours=1),
            "from_address": f"{w} Hiring <jobs@{w.lower()}.example>", "subject": f"Subject {w} {n}", "summary": f"Summary {w} {n}", "confidence": 0.9,
            "classification": ["Interview", "Recruiter Reply", "Rejection", "Assessment"][n % 4], "needs_review": n <= questions, "direction": "in",
            "summary_source": "rules" if linked else "pending", "processed_at": ago(days=n)})
    for n in range(1, questions + 1):
        kind = ["unmatched_email", "blocked_status_change", "new_application", "conflict"][n % 4]
        out["review_items"].append({
            "id": p.base + n, "type": kind, "app_code": code(n), "gmail_message_id": mail_id(n), "reason": f"Reason {w}", "status": "open",
            "payload": {"subject": f"Payload {w}", "suggested_status": "Interview Scheduled", "suggested_app_code": code(n), "company": COMPANIES[n - 1],
                        "role": f"Analyst {w}", "draft": {"company": f"{w} Works", "role": f"Clerk {w}", "date_applied": day(3), "platform": "Other"}},
            "created_at": ago(days=n), "resolved_at": None})
    out["review_items"].append({"id": p.base + 90, "type": "conflict", "app_code": code(1), "gmail_message_id": mail_id(1), "reason": f"Old {w}",
                                "status": "dismissed", "payload": {"subject": f"Old {w}"}, "created_at": ago(days=5), "resolved_at": ago(days=4)})
    for n in range(1, p.base // 1000 + 2):
        out["ai_usage"].append({"id": p.base + n, "called_at": ago(hours=n), "model": f"model-{w}", "purpose": "classify:v1", "gmail_message_id": mail_id(n),
                                "tokens_in": p.base, "tokens_out": n, "latency_ms": 5, "success": n > 1, "error": f"Error {w}" if n == 1 else None})
    state = {"last_sync_at": {"at": ago(hours=2), "summary": {"matched": p.base, "errors": 0, "partial": False, "word": w}},
             "last_history_id": {"id": str(p.base)}, "notifications_read": {"ids": {f"email:{mail_id(1)}": ago(hours=1), f"x:{w}": ago(hours=1)}},
             "away_digest": {"since": ago(days=1), "items": [{"gmail_message_id": mail_id(1), "app_code": code(1), "subject": f"Away {w}", "company": w,
                                                              "received_at": ago(days=1), "needs_review": False, "kind": "status", "text": f"Away {w}"}]},
             "sent_backfill_done": {"at": ago(days=3), "since": ago(days=30), "listed": 0}, "followups_dirty": {"codes": []},
             "weekly_insight": {"week": "2020-01-06", "text": f"Insight {w}", "source": "template", "numbers": {}, "generated_on": "2020-01-06"}}
    if gmail:
        state["gmail_connection"] = {"id": f"c-{p.key}", "email": p.email, "connected_at": ago(days=6)}
        state["gmail_caught_up"] = {"id": f"c-{p.key}"}
    for k, v in state.items():
        out["sync_state"].append({"key": k, "value": v, "updated_at": ago(hours=2)})
    for t, rows in out.items():
        for r in rows:
            r["user_id"] = p.id
    if rooted:
        out["app_code_counters"] = [{"user_id": p.id, "last_number": apps}]
    return out


def account(p, now, **over):
    """The row of `users`, as after a first sign-in ten days ago, with the welcome steps behind them."""
    then = (now - timedelta(days=10)).isoformat()
    return {"id": p.id, "email": p.email, "google_id": p.google_id, "name": p.name, "picture": f"https://pictures.example/{p.key}.png", "role": p.role,
            "status": "active", "time_zone": p.zone, "created_at": then, "joined_at": then, "last_sign_in_at": then, "welcomed_at": then,
            **over}


# ---- the two places --------------------------------------------------------------------------------------------------


def _jsonable(v):
    return json.loads(json.dumps(v, default=str))


class Memory:
    """The data in this process."""

    def __init__(self):
        self.db = PeopleDB()

    @property
    def client(self):
        return self.db

    def put(self, tables):
        """Rows as they are, without triggers."""
        for t, rows in tables.items():
            for r in rows:
                r = _jsonable(r)
                if t == "users":
                    r["email_key"] = email_key(r["email"])
                if "id" in r and isinstance(r["id"], int):
                    self.db.ids[t] = max(self.db.ids.get(t, 0), r["id"])
                self.db.tables[t].append(r)
        for t in tables:
            self.db.check(t)

    def rows(self, table, **where):
        with self.db.lock:
            return _jsonable([r for r in self.db.tables[table] if all(str(r.get(k)) == str(v) for k, v in where.items())])

    def tables(self):
        return list(self.db.tables)

    def change(self, table, where, **values):
        with self.db.lock:
            hit = [r for r in self.db.tables[table] if all(r.get(k) == v for k, v in where.items())]
            for r in hit:
                r.update(_jsonable(values))
                if table == "users":
                    r["email_key"] = email_key(r["email"])
        return len(hit)

    def wipe(self):
        for t in self.db.tables:
            self.db.tables[t] = []


def _connect(database=None, **kw):
    host = urlparse(SERVER).hostname
    assert host in ("127.0.0.1", "localhost", "::1"), "these tests create and drop databases: only on this machine"
    return psycopg.connect(make_conninfo(SERVER, **({"dbname": database} if database else {})), autocommit=True, **kw)


def script(name):
    """The migration or way back whose file name contains `name`."""
    found = [f for d in (MIGRATIONS, ROLLBACKS) if d.exists() for f in sorted(d.glob("*.sql")) if name in f.name]
    assert len(found) == 1, f"{len(found)} files named *{name}*: {[f.name for f in found]}"
    return found[0].read_text(encoding="utf-8")


def before_accounts():
    """The migrations that are live today, in order."""
    files = [f for f in sorted(MIGRATIONS.glob("*.sql")) if "_accounts_step_" not in f.name and "_joining" not in f.name]
    assert len(files) == 4, [f.name for f in files]
    return [f.read_text(encoding="utf-8") for f in files]


# What a Supabase project has before the first migration: its roles, their default rights on new tables, and one function.
SUPABASE = """
do $$ declare r text; begin
  foreach r in array array['anon', 'authenticated', 'service_role'] loop
    if not exists (select 1 from pg_roles where rolname = r) then execute format('create role %I', r); end if;
  end loop;
  if not (select rolbypassrls from pg_roles where rolname = 'service_role') then alter role service_role bypassrls; end if;
end $$;
grant usage on schema public to anon, authenticated, service_role;
alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
alter default privileges in schema public grant all on sequences to anon, authenticated, service_role;
alter default privileges in schema public grant execute on functions to anon, authenticated, service_role;
create function public.rls_auto_enable() returns void language sql as 'select';
"""


def template(stage):
    """The name of a database to copy: "before" (what is live today) or "after" (all migrations, on an empty database)."""
    steps = [SUPABASE, *before_accounts()] + ([script(s) for s in STEPS] if stage == "after" else [])
    name = f"tst_tpl_{stage}_" + hashlib.sha256("\0".join(steps).encode()).hexdigest()[:12]
    with _connect() as c:
        c.execute("select pg_advisory_lock(712001)")
        if not c.execute("select 1 from pg_database where datname = %s", (name,)).fetchone():
            making = f"tst_new_{os.getpid()}"
            c.execute(sql.SQL("drop database if exists {} with (force)").format(sql.Identifier(making)))
            c.execute(sql.SQL("create database {}").format(sql.Identifier(making)))
            with _connect(making) as new:
                for s in steps:
                    new.execute(s)
            c.execute(sql.SQL("alter database {} rename to {}").format(sql.Identifier(making), sql.Identifier(name)))
    return name


_created = []


def database(stage, tag):
    """A fresh database of this process. It is dropped when the process ends."""
    name = f"tst_{tag}_{os.getpid()}_{len(_created)}"
    source = template(stage)
    with _connect() as c:
        c.execute(sql.SQL("drop database if exists {} with (force)").format(sql.Identifier(name)))
        for left in range(20, -1, -1):
            try:
                c.execute(sql.SQL("create database {} template {} strategy wal_log").format(sql.Identifier(name), sql.Identifier(source)))
                break
            except psycopg.errors.ObjectInUse:  # another process is copying it right now
                if not left:
                    raise
                time.sleep(0.1)
        c.execute(sql.SQL("alter database {} set timezone to 'UTC'").format(sql.Identifier(name)))  # as the live project
    _created.append(name)
    return name


def drop(name):
    with _connect() as c:
        c.execute(sql.SQL("drop database if exists {} with (force)").format(sql.Identifier(name)))
    if name in _created:
        _created.remove(name)


class Rest:
    """One PostgREST in front of one database, as the role the backend's key stands for."""

    def __init__(self, name):
        self.port = next(p for p in _shuffled(PORTS) if _free(p))
        env = {**os.environ, "PGRST_DB_URI": make_conninfo(SERVER, dbname=name), "PGRST_DB_SCHEMAS": "public", "PGRST_DB_ANON_ROLE": "service_role",
               "PGRST_SERVER_PORT": str(self.port), "PGRST_SERVER_HOST": "127.0.0.1", "PGRST_LOG_LEVEL": "crit", "PGRST_DB_POOL": "20",
               "PGRST_DB_MAX_ROWS": "1000"}  # as the live project: a longer answer is cut without a word
        self.process = subprocess.Popen([POSTGREST], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.url = f"http://127.0.0.1:{self.port}"
        end = time.monotonic() + 30
        while True:
            try:
                if httpx.get(f"{self.url}/users?select=id&limit=1").status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            assert self.process.poll() is None, "PostgREST ended at once (is libpq on the PATH?)"
            assert time.monotonic() < end, "PostgREST never answered"
            time.sleep(0.05)

    def client(self):
        """The builders the app uses, with every request reported (recorded.py)."""
        c = SyncPostgrestClient(self.url, http_client=httpx.Client(base_url=self.url, timeout=30))
        c.session.event_hooks = {"request": [recorded.of_request]}
        return c

    def stop(self):
        self.process.terminate()
        self.process.wait(10)


def _shuffled(ports):
    start = os.getpid() % len(ports)
    return [*ports[start:], *ports[:start]]


def _free(port):
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


class Postgres:
    """The data in this process's own database."""

    _one = _broken = None

    @classmethod
    def ready(cls):
        assert not cls._broken, cls._broken  # one database for the run, not one for every test that finds PostgREST does not start
        if cls._one is None:
            try:
                cls._one = cls()
            except Exception as e:
                cls._broken = f"no database for these tests: {e}"
                raise
        cls._one.wipe()
        return cls._one

    def __init__(self):
        self.name = database("after", "w")
        self.c = _connect(self.name)
        self.lock = threading.RLock()
        self.rest = Rest(self.name)
        self.client = self.rest.client()
        self.names = [r[0] for r in self.c.execute("select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
                                                   "where n.nspname = 'public' and c.relkind in ('r', 'p') order by 1")]

    def tables(self):
        return self.names

    def wipe(self):
        self.c.execute(sql.SQL("truncate {} restart identity cascade").format(sql.SQL(", ").join(sql.Identifier("public", t) for t in self.names)))

    def put(self, tables):
        put(self.c, tables)

    def rows(self, table, **where):
        test = sql.SQL(" and ").join([sql.SQL("true"), *(sql.SQL("{}::text = {}").format(sql.Identifier(k), sql.Literal(str(v))) for k, v in where.items())])
        with self.lock:
            return [r[0] for r in self.c.execute(sql.SQL("select to_jsonb(t) from public.{} t where {}").format(sql.Identifier(table), test))]

    def change(self, table, where, **values):
        def pairs(d):
            return [sql.SQL("{} = {}").format(sql.Identifier(k), sql.Literal(Jsonb(v) if isinstance(v, (dict, list)) else v)) for k, v in d.items()]
        with self.lock:
            return self.c.execute(sql.SQL("update public.{} set {} where {}").format(sql.Identifier(table), sql.SQL(", ").join(pairs(values)),
                                                                                    sql.SQL(" and ").join(pairs(where)))).rowcount


def put(c, tables):
    """Rows as they are: no trigger runs, links are not looked at (test_accounts_migrations.py does)."""
    with c.transaction():
        c.execute("set local session_replication_role = replica")
        for t, rows in tables.items():
            if rows:
                cols = sql.SQL(", ").join(map(sql.Identifier, rows[0]))
                c.execute(sql.SQL("insert into public.{0} ({1}) overriding system value select {1} from jsonb_populate_recordset(null::public.{0}, %s)")
                          .format(sql.Identifier(t), cols), (Jsonb(_jsonable(rows)),))
        for t in recorded.PERSONAL:  # new rows of the app come after the ones put here
            if tables.get(t) and "id" in tables[t][0]:
                c.execute(sql.SQL("select setval(pg_get_serial_sequence({}, 'id'), (select max(id) from public.{}))").format(
                    sql.Literal(f"public.{t}"), sql.Identifier(t)))


@atexit.register
def _clean_up():
    if Postgres._one:
        Postgres._one.rest.stop()
        Postgres._one.c.close()
    for name in list(_created):
        drop(name)


# ---- the app with all of them ----------------------------------------------------------------------------------------


class Tab:
    """One browser of one person."""

    def __init__(self, world, http, person=None):
        self.w, self.http, self.person = world, http, person

    def call(self, method, path, **kw):
        return self.http.request(method, path, **kw)

    def get(self, path, **params):
        r = self.http.get(path, params=params or None)
        assert r.status_code == 200, (path, r.status_code, r.text)
        return r.json()

    def post(self, path, body=None, status=200):
        r = self.http.post(path, json=body)
        assert r.status_code == status, (path, r.status_code, r.text)
        return r.json()

    @property
    def signed_in(self):
        return self.http.get("/auth/me").status_code == 200

    def again(self):
        """The same browser, usable from another thread."""
        return Tab(self.w, self.w.browser(dict(self.http.cookies)), self.person)


def limiters(app):
    """Every sliding-window limiter the app keeps, wherever it keeps it."""
    kept = [v for name, m in list(sys.modules.items()) if m and name.startswith("app.") for v in vars(m).values()]
    return [v for v in (*kept, *app.state._state.values()) if isinstance(v, Limiter)]


class Accounts(World):
    """The app, its data, Google, and as many browsers as a test wants."""

    def __init__(self, mp, place):
        self.place = place
        super().__init__(mp, db=place.client)

    def close(self):
        self.google.let_go()
        self.finish_all()
        self._tab.__exit__(None, None, None)
        config.get_settings.cache_clear()

    def reset_memory(self):
        super().reset_memory()
        for limiter in limiters(self.app):
            limiter.__init__()

    # -- who there is
    def move_in(self, *people, gmail=True, **over):
        """These people have joined, with everything `belongings` says. `over`: columns of their users row."""
        for p in people:
            self.google.profiles[p.email.lower()] = {"sub": p.google_id, "name": p.name, "picture": f"https://pictures.example/{p.key}.png"}
            self.google.boxes.setdefault(p.email.lower(), {})
            rows = belongings(p, self.clock.now, gmail=gmail)
            if gmail:
                token = self.google.issue(p.email)
                rows["sync_state"].append({"key": "gmail_refresh_token", "value": {"v": 2, "ciphertext": crypto.encrypt(token, TOKEN_KEY, 2)},
                                           "updated_at": self.clock.now.isoformat(), "user_id": p.id})
            self.place.put({"users": [account(p, self.clock.now, **over)], **rows})
        return self

    def add_account(self, p, **over):
        """A person with nothing but the row in `users`."""
        self.google.profiles.setdefault(p.email.lower(), {"sub": p.google_id, "name": p.name, "picture": None})
        self.google.boxes.setdefault(p.email.lower(), {})
        self.place.put({"users": [account(p, self.clock.now, **over)]})

    def enter(self, person, email=None, *, zone=None, **consent):
        """The person signs in with a browser of their own."""
        tab = Tab(self, self.browser(), person)
        where = self.sign_in_at(tab, email or person.email, zone=zone, **consent)
        assert where == f"{FRONT}/", where
        self.app.state.auth_limits.__init__()  # twenty sign-ins a minute from one address is a test of its own
        return tab

    def sign_in_at(self, tab, email, *, zone=None, **consent):
        """The whole round trip. Returns where the browser ends up."""
        r = tab.http.get("/auth/login", params={"tz": zone} if zone else None)
        assert r.status_code == 302, r.text
        return self.come_back(self.google.consent(r.headers["location"], email, **consent), http=tab.http)

    def connect_at(self, tab, email=None, **consent):
        """The Gmail permission screen, answered as `email`. Returns the result code the settings page gets."""
        return self.code(self.come_back(self.google.consent(self.start_connect(http=tab.http), email or tab.person.email, **consent), http=tab.http))

    def stranger(self, cookies=None, **headers):
        return Tab(self, self.browser(cookies, **headers))

    # -- what is stored
    def whose(self, person_id):
        """Every row of every table that belongs to one person, their own row included."""
        out = {}
        for t in self.place.tables():
            col = "id" if t == "users" else "user_id" if t != "sign_ins" else None
            if col:
                out[t] = sorted((json.dumps(r, sort_keys=True) for r in self.place.rows(t, **{col: person_id})))
        return out

    def everything(self):
        return {t: sorted(json.dumps(r, sort_keys=True) for r in self.place.rows(t)) for t in self.place.tables()}

    def state(self, person, key):
        got = self.place.rows("sync_state", user_id=person.id, key=key)
        return got[0]["value"] if got else None

    def user(self, person):
        got = self.place.rows("users", id=person.id)
        return got[0] if got else None

    @contextmanager
    def untouched(self, *people):
        """Nothing that belongs to these people changes in the block."""
        before = {p.id: self.whose(p.id) for p in people}
        yield
        for p in people:
            now = self.whose(p.id)
            for t in now:
                assert now[t] == before[p.id][t], f"{t} of {p.key} changed"

    # -- syncs of several people
    def start(self, tab):
        out = tab.post("/sync", status=202)
        assert out["started"] is True, out
        return out

    def finish(self, tab):
        """Wait until this person's sync is over. Returns GET /sync/status."""
        got = {}

        def over():
            got["st"] = tab.get("/sync/status")
            return not got["st"]["syncing"]
        until(over, f"the sync of {tab.person.key} never ended")
        return got["st"]

    def finish_all(self):
        until(lambda: not any(j.running for j in list(sync_job.JOBS.jobs.values())), "a sync outlived its test")

    def deliver(self, person, *mails):
        for m in mails:
            self.google.boxes.setdefault(person.email.lower(), {})[m["id"]] = m


def letter(p, n, *, at, subject=None, text=None, sender=None, thread=None, **kw):
    """Mail number n in this person's mailbox: the same id and thread as everybody else's number n, their own word in every text."""
    return mail(mail_id(n), sender or f"{p.word} Hiring <jobs@{p.word.lower()}.example>", subject or f"Subject {p.word} {n}",
                text or f"Hello, a word about your application from {p.word}. Regards", thread=thread or f"t-{n}", at=at, to=f"{p.name} <{p.email}>", **kw)


def traces_of(person, text):
    low = text.lower()
    return [t for t in person.traces if t in low]


def seen_by(response):
    """Everything an answer says, headers included; the session cookie as the text it carries, a zip as the names and texts of its files."""
    if response.content.startswith(b"PK"):
        with zipfile.ZipFile(io.BytesIO(response.content)) as z:
            body = "\n".join(f"{n}\n{z.read(n).decode('utf-8-sig')}" for n in z.namelist())
    else:
        body = response.text
    out = [body, *(f"{k}: {v}" for k, v in response.headers.items())]
    for v in response.headers.get_list("set-cookie"):
        m = re.match(r"jt_session=([^.;]+)", v)
        if m:
            out.append(base64.b64decode(m.group(1) + "=" * (-len(m.group(1)) % 4)).decode("latin-1"))
    return "\n".join(out)


def assert_nothing_of(people, response):
    text = seen_by(response)
    for p in people:
        assert not traces_of(p, text), f"{response.request.method} {response.request.url.path} shows {p.key}: {traces_of(p, text)}\n{text[:2000]}"


@pytest.fixture(params=["memory", pytest.param("postgres", marks=needs_postgres)])
def w(request, monkeypatch):
    """The app without anybody in it."""
    world = Accounts(monkeypatch, Memory() if request.param == "memory" else Postgres.ready())
    yield world
    world.close()


@pytest.fixture
def three(w):
    """Owner, Ana and Ben, all joined, with Gmail connected."""
    return w.move_in(*EVERYBODY)
