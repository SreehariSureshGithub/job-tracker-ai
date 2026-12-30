"""The database with accounts, in memory: the rules of the schema after migration step 3 that the app relies on, for the tests that must run
without a Postgres. What it checks is written down from the contract, not from the app or the migrations; test_accounts_migrations.py holds
the real schema to the same rules.

Selecting, filtering and ordering is the demo's own query builder; everything that writes is here.
"""
import copy
import json
import uuid
from datetime import datetime, timezone

from postgrest.exceptions import APIError

import recorded
from app import public_ids
from app.constants import PLATFORMS, STATUSES
from app.demo.store import DemoDB, Query, Result

OWNER_ID = "0a0a0a0a-1111-4111-8111-000000000001"  # the owner in every test
TABLES = (*recorded.PERSONAL, *recorded.SYSTEM)

UNIQUE = {  # the first one is the primary key
    "applications": [("user_id", "app_code")], "emails": [("user_id", "gmail_message_id")], "sync_state": [("user_id", "key")],
    "activity_log": [("id",)], "review_items": [("id",)], "ai_usage": [("id",)],
    "users": [("id",), ("email_key",), ("google_id",)], "sessions": [("id_hash",)], "sign_ins": [("id_hash",)], "app_code_counters": [("user_id",)],
}
IDENTITY = {"review_items", "activity_log", "ai_usage"}
CHECKS = {
    "applications": {"platform": set(PLATFORMS), "status": set(STATUSES), "updated_by": {"claude", "app", "user"}},
    "emails": {"classification": {"Rejection", "Interview", "Assessment", "Recruiter Reply", "Auto-ack", "Application Confirmation",
                                  "Irrelevant", "Unknown", None},
               "summary_source": {"ai", "rules", "pending"}, "direction": {"in", "out", None}},
    "review_items": {"type": {"unmatched_email", "blocked_status_change", "conflict", "new_application", "unsure_email"},
                     "status": {"open", "approved", "dismissed", "reassigned"}},
    "users": {"role": {"owner", "member"}, "status": {"invited", "active", "blocked"}},
    "sign_ins": {"purpose": {"login", "connect"}},
}
NOT_NULL = {"applications": ("date_applied", "company", "role", "last_update_date", "gmail_thread_ids"), "emails": ("gmail_message_id", "gmail_thread_id"),
            "review_items": ("payload",), "sync_state": ("key", "value"), "ai_usage": ("model", "success"), "users": ("email", "time_zone"),
            "sessions": ("id_hash", "user_id", "created_at", "seen_at"), "sign_ins": ("id_hash", "state", "verifier", "purpose", "created_at")}
LINKS = {"emails": {"app_code": ("applications", "app_code")}, "activity_log": {"app_code": ("applications", "app_code")},
         "review_items": {"app_code": ("applications", "app_code"), "gmail_message_id": ("emails", "gmail_message_id")}}


def shown(item_id, user_id=OWNER_ID):
    """The number under which a page of this person knows the review item with this id (app/public_ids.py)."""
    return public_ids.public(public_ids.REVIEW, user_id, item_id)


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def _today():
    return datetime.now(timezone.utc).date().isoformat()


DEFAULTS = {
    "applications": lambda: {"date_applied": _today(), "location": None, "platform": "Other", "job_ref": None, "contact": None, "status": "Waiting for Reply",
                             "last_update_date": _today(), "latest_reply_summary": None, "notes": None, "gmail_thread_ids": [], "follow_up_count": 0,
                             "last_follow_up_date": None, "status_locked": False, "updated_by": "app", "interview_at": None, "created_at": now_iso(),
                             "updated_at": now_iso()},
    "emails": lambda: {"app_code": None, "from_address": None, "subject": None, "received_at": None, "classification": None, "confidence": None,
                       "summary": None, "summary_source": "pending", "needs_review": False, "processed_at": now_iso(), "direction": None},
    "review_items": lambda: {"app_code": None, "gmail_message_id": None, "payload": {}, "reason": None, "status": "open", "created_at": now_iso(),
                             "resolved_at": None},
    "activity_log": lambda: {"app_code": None, "changes": None, "created_at": now_iso()},
    "ai_usage": lambda: {"called_at": now_iso(), "purpose": None, "gmail_message_id": None, "tokens_in": None, "tokens_out": None, "latency_ms": None,
                         "error": None},
    "sync_state": lambda: {"updated_at": now_iso()},
    "users": lambda: {"id": str(uuid.uuid4()), "google_id": None, "name": None, "picture": None, "role": "member", "status": "invited",
                      "time_zone": "Asia/Dubai", "created_at": now_iso(), "joined_at": None, "last_sign_in_at": None, "welcomed_at": None},
    "sessions": lambda: {"created_at": now_iso(), "seen_at": now_iso()},
    "sign_ins": lambda: {"purpose": "login", "session_hash": None, "time_zone": None, "created_at": now_iso()},
    "app_code_counters": lambda: {"last_number": 0},
}


def email_key(address):
    """One person's address however it is written: contract section 1."""
    local, _, domain = address.strip().lower().rpartition("@")
    if domain in ("gmail.com", "googlemail.com"):
        local, domain = local.split("+")[0].replace(".", ""), "gmail.com"
    return f"{local}@{domain}"


def refuse(message, code):
    raise APIError({"message": message, "code": code})


class PeopleQuery(Query):
    def __init__(self, db, table):
        super().__init__(db, table)
        self.whose, self.filtered = [], []

    # -- building
    def _filter(self, col, test):
        self.filtered.append(col)
        self.filters.append(test)
        return self

    def eq(self, col, val):
        self.filtered.append(col)
        if col == "user_id":
            self.whose.append(val)
            self.filters.append(lambda r: self.db.whose(self.name, r) == str(val))
            return self
        if "->>" in col:  # a key inside a jsonb column
            base, key = col.split("->>")
            self.filters.append(lambda r: str((r.get(base) or {}).get(key)) == str(val))
            return self
        return super().eq(col, val)

    def contains(self, col, val):
        def ok(r):
            have = r.get(col)
            if isinstance(val, dict):
                return isinstance(have, dict) and all(have.get(k) == v for k, v in val.items())
            return set(val) <= set(have or [])
        return self._filter(col, ok)

    def overlaps(self, col, val):
        return self._filter(col, lambda r: bool(set(val) & set(r.get(col) or [])))

    def delete(self, **_kw):
        self.op = "delete"
        return self

    # -- execution
    def execute(self):
        rows = self._rows() if self.op in ("insert", "upsert", "update") else []
        recorded.report(self.op, self.name, people_filtered=self.whose, filters=self.filtered, rows=rows, on_conflict=self.on_conflict,
                        columns=self.cols)
        if self.op == "select":
            return super().execute()
        self.db.before_write(self.name)
        with self.db.lock:
            backup = copy.deepcopy(self.db.tables)
            try:
                res = super().execute()
                self.db.check(self.name)
            except APIError:  # a refused statement changes nothing
                self.db.tables = backup
                raise
        return res

    def _new(self, data):
        db, t = self.db, self.name
        row = {**DEFAULTS[t](), **copy.deepcopy(data)}
        if t in recorded.PERSONAL and row.get("user_id") is None:
            refuse(f'null value in column "user_id" of relation "{t}" violates not-null constraint', "23502")
        if t in IDENTITY:
            row["id"] = db._next_id(t)
        if t == "applications":
            counter = db.counter(row["user_id"])
            if row.get("app_code") is None:
                counter["last_number"] += 1
                row["app_code"] = f"APP-{counter['last_number']:03d}"
            else:
                counter["last_number"] = max(counter["last_number"], int(row["app_code"].split("-")[1]))
        if t == "users":
            row["email_key"] = email_key(row["email"])
        return row

    def _add(self, row):
        self.db.tables[self.name].append(row)
        if self.name == "applications":
            self.db.log(row, "created", {k: v for k, v in row.items() if k != "user_id"})
        return copy.deepcopy(row)

    def _insert(self):
        return Result([self._add(self._new(data)) for data in self._rows()])

    def _upsert(self):
        key = tuple(c.strip() for c in self.on_conflict.split(",")) if self.on_conflict else UNIQUE[self.name][0]
        if set(key) not in [set(u) for u in UNIQUE[self.name]]:
            refuse("there is no unique or exclusion constraint matching the ON CONFLICT specification", "42P10")
        out = []
        for data in self._rows():
            if self.name in recorded.PERSONAL and data.get("user_id") is None:
                refuse(f'null value in column "user_id" of relation "{self.name}" violates not-null constraint', "23502")
            existing = next((r for r in self.db.tables[self.name] if all(self.db.value(self.name, r, k) == data.get(k) for k in key)), None)
            if existing is None:
                out.append(self._add(self._new(data)))
            elif not self.ignore_duplicates:
                out.append(self._change(existing, data))
        return Result(out)

    def _change(self, row, values):
        old = copy.deepcopy(row)
        row.update(copy.deepcopy(values))
        if self.name in recorded.PERSONAL and row.get("user_id") != old.get("user_id") and row.get("user_id") != self.db.whose(self.name, old):
            refuse("the person a row belongs to cannot change", "P0001")
        if self.name == "applications":
            row["updated_at"] = self.db._stamp(old.get("updated_at"))
            diff = {k: {"from": old.get(k), "to": v} for k, v in row.items() if k not in ("updated_at", "user_id") and old.get(k) != v}
            if diff:
                self.db.log(row, "updated", diff)
        if self.name == "users":
            row["email_key"] = email_key(row["email"])
        return copy.deepcopy(row)

    def _update(self):
        return Result([self._change(r, self.payload) for r in self._match()])

    def _delete(self):
        gone, db = self._match(), self.db
        db.tables[self.name] = [r for r in db.tables[self.name] if not any(r is g for g in gone)]
        if self.name == "users":
            ids = {r["id"] for r in gone}
            for t in recorded.PERSONAL:
                if any(db.whose(t, r) in ids for r in db.tables[t]):
                    refuse(f"the person still has rows in {t}", "23503")
            for t in ("sessions", "app_code_counters"):
                db.tables[t] = [r for r in db.tables[t] if r["user_id"] not in ids]
        elif self.name == "applications":
            codes = {(db.whose("applications", r), r["app_code"]) for r in gone}
            db.tables["activity_log"] = [r for r in db.tables["activity_log"] if (db.whose("activity_log", r), r["app_code"]) not in codes]
            for t in ("emails", "review_items"):
                for r in db.tables[t]:
                    if (db.whose(t, r), r["app_code"]) in codes:
                        r["app_code"] = None
        elif self.name == "emails":
            ids = {(db.whose("emails", r), r["gmail_message_id"]) for r in gone}
            for r in db.tables["review_items"]:
                if (db.whose("review_items", r), r["gmail_message_id"]) in ids:
                    r["gmail_message_id"] = None
        return Result(copy.deepcopy(gone))


class PersonCall:
    """`delete_person(p_user)`: contract of phase 3, section 1. All of one person or, for the owner, an exception and nothing."""

    def __init__(self, db, name, given):
        self.db, self.name, self.given = db, name, given

    def execute(self):
        recorded.of_call(self.name, self.given)
        if self.name != "delete_person" or set(self.given) != {"p_user"}:
            refuse(f"Could not find the function public.{self.name} with these parameters", "PGRST202")
        db, who = self.db, str(self.given["p_user"])
        db.before_write("users")
        with db.lock:
            row = next((r for r in db.tables["users"] if r["id"] == who), None)
            if row and row["role"] == "owner":
                refuse("the owner cannot be deleted", "P0001")
            hashes = {s["id_hash"] for s in db.tables["sessions"] if s["user_id"] == who}
            db.tables["sign_ins"] = [r for r in db.tables["sign_ins"] if r.get("session_hash") not in hashes]
            for t in (*recorded.PERSONAL, "sessions", "app_code_counters"):
                db.tables[t] = [r for r in db.tables[t] if db.whose(t, r) != who]
            db.tables["users"] = [r for r in db.tables["users"] if r["id"] != who]
        return Result(row is not None)


class PeopleDB(DemoDB):
    """`default_user`: whose the rows are that a test put into `tables` by hand without saying it. None: such a row is an error."""

    def __init__(self, default_user=None):
        super().__init__({t: [] for t in TABLES}, 0, {})
        self.default_user = default_user
        self.writes = 0

    def table(self, name):
        if name not in TABLES:
            refuse(f"relation {name} does not exist", "42P01")
        return PeopleQuery(self, name)

    def rpc(self, name, given=None, **_kw):
        return PersonCall(self, name, dict(given or {}))

    def before_write(self, table):
        self.writes += 1

    def whose(self, table, row):
        who = row.get("user_id", self.default_user)
        assert who is not None or table == "sign_ins", f"a test put a row into {table} that belongs to nobody"
        return str(who)

    def value(self, table, row, col):
        return self.whose(table, row) if col == "user_id" else row.get(col)

    def counter(self, user_id):
        found = next((r for r in self.tables["app_code_counters"] if r["user_id"] == user_id), None)
        if found is None:
            found = {"user_id": user_id, "last_number": 0}
            self.tables["app_code_counters"].append(found)
        return found

    def log(self, app, action, changes):
        row = {"id": self._next_id("activity_log"), "app_code": app["app_code"], "actor": app["updated_by"], "action": action,
               "changes": copy.deepcopy(changes), "created_at": now_iso()}
        if "user_id" in app:
            row["user_id"] = app["user_id"]
        self.tables["activity_log"].append(row)

    def check(self, table):
        """The constraints of the whole table, after a statement that wrote to it."""
        rows, people = self.tables[table], {r["id"]: r for r in self.tables["users"]}
        for row in rows:
            json.dumps(row)  # what is not JSON cannot be sent to PostgREST at all
            for col, allowed in CHECKS.get(table, {}).items():
                if row.get(col) not in allowed:
                    refuse(f"{table}.{col} = {row.get(col)!r} violates its check constraint", "23514")
            for col in NOT_NULL.get(table, ()):
                if row.get(col) is None:
                    refuse(f"null value in {table}.{col}", "23502")
            if "user_id" in row and row["user_id"] not in people:
                refuse(f"{table}.user_id is not in users", "23503")
            for col, (other, key) in LINKS.get(table, {}).items():
                if row.get(col) is not None and not any(r[key] == row[col] and self.whose(other, r) == self.whose(table, row) for r in self.tables[other]):
                    refuse(f"{table}.{col} = {row[col]!r} is not in {other} of the same person", "23503")
        if table == "review_items":
            seen = set()
            for r in rows:
                if (r["status"] == "open") != (r.get("resolved_at") is None):
                    refuse("review_items_resolved_consistent", "23514")
                one = (self.whose(table, r), r["type"], r.get("gmail_message_id"))
                if r["status"] == "open" and one[2] is not None:
                    if one in seen:
                        refuse("duplicate key value violates unique constraint", "23505")
                    seen.add(one)
        if table == "users":
            if sum(r["role"] == "owner" for r in rows) > 1:
                refuse("duplicate key value violates unique constraint (one owner)", "23505")
            if any(r["role"] == "owner" and r["status"] != "active" or not r["email"].isascii() for r in rows):
                refuse("users violates its check constraint", "23514")
        for key in UNIQUE[table]:
            values = [tuple(self.value(table, r, c) for c in key) for r in rows]
            values = [v for v in values if None not in v]
            if len(values) != len(set(values)):
                refuse("duplicate key value violates unique constraint", "23505")
