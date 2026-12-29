"""In-memory stand-in for the Supabase client, used only in demo mode.

It implements the small part of the PostgREST query builder this app uses (select / insert / update / upsert with
eq, neq, in_, gt, gte, lt, lte, is_, not_.is_, order, limit, range, count="exact") and mirrors the database's own
behaviour that the app relies on:
- column defaults from supabase/migrations (applications, emails, review_items, activity_log, ai_usage, sync_state);
- app_code from a sequence ("APP-001"), identity ids;
- the applications triggers: updated_at is stamped on every update, and activity_log gets a 'created' row with the new
  row, or an 'updated' row with {field: {from, to}} for every changed column except updated_at, actor = updated_by;
- the unique "one open review item per (type, e-mail)" index (raises an APIError with code 23505, like PostgREST).
Nothing here does I/O.
"""
from __future__ import annotations

import copy
import re
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Any

from postgrest.exceptions import APIError

_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _key(v: Any) -> Any:
    """Comparable form: timestamps and dates by value (PostgREST compares typed columns, not strings)."""
    if isinstance(v, str):
        if _TS.match(v):
            return datetime.fromisoformat(v.replace("Z", "+00:00"))
        if _DATE.match(v):
            return datetime.combine(date.fromisoformat(v), datetime.min.time(), tzinfo=timezone.utc)
    if isinstance(v, date) and not isinstance(v, datetime):
        return datetime.combine(v, datetime.min.time(), tzinfo=timezone.utc)
    return v


def _eq(a: Any, b: Any) -> bool:
    if isinstance(b, bool) or isinstance(a, bool):
        return a is b or (str(a).lower() == str(b).lower())
    try:
        return _key(a) == _key(b)
    except TypeError:
        return str(a) == str(b)


def _cmp(a: Any, b: Any) -> int | None:
    if a is None:
        return None
    ka, kb = _key(a), _key(b)
    try:
        return (ka > kb) - (ka < kb)
    except TypeError:
        sa, sb = str(a), str(b)
        return (sa > sb) - (sa < sb)


class Result:
    def __init__(self, data: list[dict], count: int | None = None):
        self.data, self.count = data, count


def _app_defaults() -> dict[str, Any]:
    today = date.today().isoformat()
    return {
        "date_applied": today, "location": None, "platform": "Other", "job_ref": None, "contact": None,
        "status": "Waiting for Reply", "last_update_date": today, "latest_reply_summary": None, "notes": None,
        "gmail_thread_ids": [], "follow_up_count": 0, "last_follow_up_date": None, "status_locked": False,
        "updated_by": "app", "interview_at": None,
    }


DEFAULTS = {
    "applications": _app_defaults,
    "emails": lambda: {"app_code": None, "from_address": None, "subject": None, "received_at": None, "classification": None,
                       "confidence": None, "summary": None, "summary_source": "pending", "needs_review": False,
                       "processed_at": now_iso(), "direction": None},
    "review_items": lambda: {"app_code": None, "gmail_message_id": None, "payload": {}, "reason": None, "status": "open",
                             "created_at": now_iso(), "resolved_at": None},
    "activity_log": lambda: {"app_code": None, "changes": None, "created_at": now_iso()},
    "ai_usage": lambda: {"called_at": now_iso(), "purpose": None, "gmail_message_id": None, "tokens_in": None,
                         "tokens_out": None, "latency_ms": None, "error": None},
    "sync_state": lambda: {"updated_at": now_iso()},
}
PRIMARY = {"applications": "app_code", "emails": "gmail_message_id", "sync_state": "key",
           "review_items": "id", "activity_log": "id", "ai_usage": "id"}
IDENTITY = {"review_items", "activity_log", "ai_usage"}


class DemoDB:
    """The tables of one visitor's demo copy."""

    user_id = "demo"  # it stands where a UserDB does; the copy holds one invented person, so nothing needs filtering

    def __init__(self, tables: dict[str, list[dict]], app_seq: int, ids: dict[str, int]):
        self.tables = tables
        self.app_seq = app_seq
        self.ids = ids
        self.lock = threading.RLock()

    def clone(self) -> "DemoDB":
        with self.lock:
            return DemoDB(copy.deepcopy(self.tables), self.app_seq, dict(self.ids))

    def table(self, name: str) -> "Query":
        if name not in PRIMARY:
            raise APIError({"message": f"relation {name} does not exist", "code": "42P01"})
        return Query(self, name)

    # -- triggers --------------------------------------------------------------------------------------------------
    def _next_id(self, table: str) -> int:
        self.ids[table] = self.ids.get(table, 0) + 1
        return self.ids[table]

    def _log(self, app_code: str, actor: str, action: str, changes: Any) -> None:
        row = {"id": self._next_id("activity_log"), "app_code": app_code, "actor": actor, "action": action,
               "changes": changes, "created_at": now_iso()}
        self.tables["activity_log"].append(row)

    def _stamp(self, old: str | None) -> str:
        ts = datetime.now(timezone.utc)
        if old and _key(old) >= ts:  # always move forward, so optimistic-concurrency checks see a new version
            ts = _key(old) + timedelta(microseconds=1)
        return ts.isoformat()


class _Not:
    def __init__(self, q: "Query"):
        self.q = q

    def is_(self, col: str, val: str) -> "Query":
        self.q.filters.append(lambda r: not _is(r.get(col), val))
        return self.q


def _is(v: Any, val: str) -> bool:
    return v is None if str(val).lower() == "null" else v is (str(val).lower() == "true")


class Query:
    def __init__(self, db: DemoDB, table: str):
        self.db, self.name = db, table
        self.op, self.cols, self.count_mode = "select", "*", None
        self.payload: Any = None
        self.filters: list = []
        self.orders: list[tuple[str, bool]] = []
        self.lim: int | None = None
        self.rng: tuple[int, int] | None = None
        self.on_conflict: str | None = None
        self.ignore_duplicates = False

    # -- operations
    def select(self, cols: str = "*", count: str | None = None) -> "Query":
        self.op, self.cols, self.count_mode = "select", cols, count
        return self

    def insert(self, rows: Any) -> "Query":
        self.op, self.payload = "insert", rows
        return self

    def update(self, values: dict) -> "Query":
        self.op, self.payload = "update", values
        return self

    def upsert(self, rows: Any, on_conflict: str | None = None, ignore_duplicates: bool = False) -> "Query":
        self.op, self.payload, self.on_conflict, self.ignore_duplicates = "upsert", rows, on_conflict, ignore_duplicates
        return self

    # -- filters
    def eq(self, col: str, val: Any) -> "Query":
        self.filters.append(lambda r: _eq(r.get(col), val))
        return self

    def neq(self, col: str, val: Any) -> "Query":
        self.filters.append(lambda r: r.get(col) is not None and not _eq(r.get(col), val))
        return self

    def in_(self, col: str, vals: list) -> "Query":
        vals = list(vals)
        self.filters.append(lambda r: any(_eq(r.get(col), v) for v in vals))
        return self

    def _rel(self, col: str, val: Any, ok) -> "Query":
        self.filters.append(lambda r: (c := _cmp(r.get(col), val)) is not None and ok(c))
        return self

    def gt(self, col: str, val: Any) -> "Query":
        return self._rel(col, val, lambda c: c > 0)

    def gte(self, col: str, val: Any) -> "Query":
        return self._rel(col, val, lambda c: c >= 0)

    def lt(self, col: str, val: Any) -> "Query":
        return self._rel(col, val, lambda c: c < 0)

    def lte(self, col: str, val: Any) -> "Query":
        return self._rel(col, val, lambda c: c <= 0)

    def is_(self, col: str, val: str) -> "Query":
        self.filters.append(lambda r: _is(r.get(col), val))
        return self

    @property
    def not_(self) -> _Not:
        return _Not(self)

    def order(self, col: str, desc: bool = False) -> "Query":
        self.orders.append((col, desc))
        return self

    def limit(self, n: int) -> "Query":
        self.lim = n
        return self

    def range(self, start: int, end: int) -> "Query":
        self.rng = (start, end)
        return self

    # -- execution
    def _match(self) -> list[dict]:
        return [r for r in self.db.tables[self.name] if all(f(r) for f in self.filters)]

    def _project(self, rows: list[dict]) -> list[dict]:
        if self.cols.strip() in ("", "*"):
            return copy.deepcopy(rows)
        cols = [c.strip() for c in self.cols.split(",") if c.strip()]
        return [copy.deepcopy({c: r.get(c) for c in cols}) for r in rows]

    def execute(self) -> Result:
        with self.db.lock:
            return getattr(self, f"_{self.op}")()

    def _select(self) -> Result:
        rows = self._match()
        for col, desc in reversed(self.orders):
            present = [r for r in rows if r.get(col) is not None]
            missing = [r for r in rows if r.get(col) is None]
            present.sort(key=lambda r: _key(r[col]), reverse=desc)
            rows = present + missing if not desc else missing + present  # Postgres: NULLS LAST asc, NULLS FIRST desc
        total = len(rows)
        if self.rng:
            rows = rows[self.rng[0] : self.rng[1] + 1]
        if self.lim is not None:
            rows = rows[: self.lim]
        return Result(self._project(rows), total if self.count_mode else None)

    def _rows(self) -> list[dict]:
        return [dict(r) for r in (self.payload if isinstance(self.payload, list) else [self.payload])]

    def _new(self, data: dict) -> dict:
        db, t = self.db, self.name
        row = {**DEFAULTS[t](), **copy.deepcopy(data)}
        if t in IDENTITY:
            row["id"] = db._next_id(t)
        if t == "applications":
            if "app_code" not in data:
                db.app_seq += 1
                row["app_code"] = f"APP-{db.app_seq:03d}"
            stamp = now_iso()
            row.setdefault("created_at", stamp)
            row.setdefault("updated_at", stamp)
        if t == "review_items" and row["status"] == "open" and row.get("gmail_message_id"):
            for r in db.tables[t]:
                if (r["status"] == "open" and r.get("gmail_message_id") == row["gmail_message_id"]
                        and r["type"] == row["type"]):
                    raise APIError({"message": "duplicate key value violates unique constraint", "code": "23505"})
        return row

    def _insert(self) -> Result:
        out = []
        for data in self._rows():
            row = self._new(data)
            key = PRIMARY[self.name]
            if self.name not in IDENTITY and any(r[key] == row[key] for r in self.db.tables[self.name]):
                raise APIError({"message": "duplicate key value violates unique constraint", "code": "23505"})
            self.db.tables[self.name].append(row)
            if self.name == "applications":
                self.db._log(row["app_code"], row["updated_by"], "created", copy.deepcopy(row))
            out.append(copy.deepcopy(row))
        return Result(out)

    def _upsert(self) -> Result:
        key = self.on_conflict or PRIMARY[self.name]
        out = []
        for data in self._rows():
            existing = next((r for r in self.db.tables[self.name] if r.get(key) == data.get(key)), None)
            if existing is None:
                row = self._new(data)
                self.db.tables[self.name].append(row)
                out.append(copy.deepcopy(row))
            elif not self.ignore_duplicates:
                existing.update(copy.deepcopy(data))
                out.append(copy.deepcopy(existing))
        return Result(out)

    def _update(self) -> Result:
        out = []
        for r in self._match():
            old = copy.deepcopy(r)
            r.update(copy.deepcopy(self.payload))
            if self.name == "applications":
                r["updated_at"] = self.db._stamp(old.get("updated_at"))
                diff = {k: {"from": old.get(k), "to": v} for k, v in r.items() if k != "updated_at" and old.get(k) != v}
                if diff:
                    self.db._log(r["app_code"], r["updated_by"], "updated", diff)
            out.append(copy.deepcopy(r))
        return Result(out)
