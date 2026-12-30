"""Apply an approved list of corrections to the tracker, and take them back.

The script knows no application, company or message: what to change comes from a private JSON file (--items), and its
output holds real data, so both stay outside the repository. It is a dry run unless --apply is given.

It works on the owner's tracker and nobody else's: the owner is the row of `users` with role 'owner' and the address in
ALLOWED_EMAIL. Every row read, written, checked, backed up or restored here is the owner's.

    cd backend
    # dry run: reads over the API (or Postgres with --database-url-env), writes FOLDER/dry-run.md and FOLDER/plan.json
    python -m scripts.repair_apply --items ITEMS.json --out FOLDER [--database-url-env NAME]
    # apply that plan: one transaction, a backup of the owner's rows first, stops if anything it touches changed
    python -m scripts.repair_apply --items ITEMS.json --apply --plan FOLDER/plan.json --database-url-env NAME
        --backup-dir DIR [--host-confirm HOST]
    # show what putting a backup back would change; with --apply, do it
    python -m scripts.repair_apply --restore BACKUP_FOLDER --database-url-env NAME
        [--apply [--host-confirm HOST] [--discard-later-changes]]

The connection string is read from the environment variable NAME and is never printed.

Items file: {"mails": {message id: emails columns}, "items": [...], "conflicts": [...], "left_open": [...]}; every item has
"key" (unique, no colon), "kind" and "reason", and the fields listed in FIELDS. "app" is an application code or the key
of a "create" item.
"""
import argparse
import copy
import json
import os
import sys
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from app import sync
from app.applications_repo import WRITABLE_COLUMNS
from app.config import get_settings
from app.constants import PLATFORMS, STATUSES
from app.emails_repo import item_message_ids
from app.matcher import SAME, compare_company, same_opening
from scripts import export_backup
from scripts.sync_dry_run import ReadOnly

REPO = Path(__file__).resolve().parents[2]
TABLES = {"applications": "app_code", "emails": "gmail_message_id", "review_items": "id", "activity_log": "id"}
RESTORE_TABLES = {**TABLES, "sync_state": "key"}
# The sync's own cursors and leftovers. Never the Gmail token, the sessions or what you have read.
SYNC_KEYS = (sync.KEY_LAST_SYNC, sync.KEY_HISTORY, sync.KEY_AWAY, sync.KEY_SENT_BACKFILL, sync.KEY_FU_DIRTY,
             "last_sync_error")
AFTER = "after-repair.json"  # what the repair left behind, beside its backup: anything else is a later change
NOW = "now()"  # in a plan: the time of the transaction that applies it
LOCAL_HOSTS = {"127.0.0.1", "localhost"}

FIELDS = {  # kind -> (required, optional), besides key, kind and reason
    "correct": ({"app"}, {"expect", "set", "mails"}),
    "status": ({"app"}, {"expect", "set", "mails"}),
    "create": ({"application"}, {"mails", "alike", "ask"}),
    "link": ({"app", "mails"}, {"unlink", "remove_threads", "add_threads", "expect", "set"}),
    "close": ({"mail", "type", "status"}, {"app"}),
    "ask": ({"type", "mail", "payload"}, {"app"}),
}
REVIEW_TYPES = ("unmatched_email", "blocked_status_change", "conflict", "new_application")
MAIL_COLUMNS = {"gmail_thread_id", "from_address", "subject", "received_at", "classification", "confidence", "summary",
                "summary_source", "needs_review", "direction"}
MAIL_UPDATABLE = {"classification", "confidence", "summary", "summary_source", "needs_review"}  # and app_code, by items
_TIMES = {"received_at", "processed_at", "created_at", "updated_at", "resolved_at", "interview_at"}


class Stop(Exception):
    """A reason not to go on, in words for whoever runs the script."""


def outside_repo(path: Path) -> Path:
    if REPO == path.resolve() or REPO in path.resolve().parents:
        raise Stop(f"{path} is inside the repository, which is public: keep it outside.")
    return path


# ---- the items file ---------------------------------------------------------------------------------------------


def check_items(spec: dict) -> dict:
    """Refuse a file that could be misread: a mistyped field would otherwise be silently left out."""
    spec = {"mails": {}, "items": [], "conflicts": [], "left_open": [], **spec}
    if extra := set(spec) - {"mails", "items", "conflicts", "left_open"}:
        raise Stop(f"unknown top-level fields: {sorted(extra)}")
    for mid, row in spec["mails"].items():
        if extra := set(row) - MAIL_COLUMNS:
            raise Stop(f"mails: unknown columns {sorted(extra)} (links come from the items, not from app_code)")
        if row.get("confidence") is not None:
            row["confidence"] = round(float(row["confidence"]), 2)  # the column holds two decimals
    keys = [i.get("key") for i in spec["items"]]
    if len(set(keys)) != len(keys) or not all(k and ":" not in k for k in keys):
        raise Stop("every item needs its own key, without a colon")
    for item in spec["items"]:
        key, kind = item["key"], item.get("kind")
        if kind not in FIELDS or not item.get("reason"):
            raise Stop(f"{key}: needs a reason and a kind out of {sorted(FIELDS)}")
        required, optional = FIELDS[kind]
        missing, extra = required - set(item), set(item) - required - optional - {"key", "kind", "reason"}
        if missing or extra:
            raise Stop(f"{key}: missing {sorted(missing)}, unknown {sorted(extra)}")
        for part in ("set", "expect", "application"):
            values = item.get(part) or {}
            if extra := set(values) - WRITABLE_COLUMNS:
                raise Stop(f"{key}: {part} has columns that cannot be written: {sorted(extra)}")
            if values.get("status") not in (None, *STATUSES) or values.get("platform") not in (None, *PLATFORMS):
                raise Stop(f"{key}: {part} has an unknown status or platform")
        if kind in ("correct", "status") and not item["app"]:
            raise Stop(f"{key}: names no application")
        if kind == "create" and not (item["application"].get("company") and item["application"].get("role")):
            raise Stop(f"{key}: a new application needs a company and a role")
        for ask in item.get("ask") or []:
            if set(ask) != {"type", "mail", "payload", "reason"}:
                raise Stop(f"{key}: each 'ask' is type, mail, payload and reason")
        asked = [item] if kind in ("ask", "close") else item.get("ask") or []
        if any(a["type"] not in REVIEW_TYPES for a in asked):
            raise Stop(f"{key}: unknown review type")
        if kind == "close" and item["status"] not in ("approved", "reassigned", "dismissed"):
            raise Stop(f"{key}: status must be approved, reassigned or dismissed")
    return spec


# ---- the plan: items + rows -> what to write. Pure -------------------------------------------------------------


def same(column: str, a, b) -> bool:
    if column in _TIMES and a and b:
        return datetime.fromisoformat(a) == datetime.fromisoformat(b)
    return a == b


def done_items(activity: list[dict]) -> dict[str, str | None]:
    """{item key: its application} for every item whose activity row says it has been applied."""
    out = {}
    for row in activity:
        if note := (row.get("changes") or {}).get("repair"):
            out[str(note.get("to")).partition(":")[0]] = row.get("app_code")
    return out


def _mails_of(item: dict) -> list[str]:
    own = [item["mail"]] if "mail" in item else list(item.get("mails") or [])
    return own + [a["mail"] for a in item.get("ask") or []]


def _ordered(items: list[dict]) -> list[dict]:
    """File order, except that a new application comes before whatever points at it."""
    creates = {i["key"]: i for i in items if i["kind"] == "create"}
    out: dict[str, dict] = {}
    for item in items:
        for ref in (item.get("app"), item.get("unlink")):
            if ref in creates:
                out.setdefault(ref, creates[ref])
        out.setdefault(item["key"], item)
    return list(out.values())


def _title(app: dict) -> str:
    return f"{app.get('company')}, {app.get('role')}"


def _mail_name(row: dict) -> str:
    return f'e-mail "{_short(row.get("subject"), 50)}" ({str(row.get("received_at") or "no date")[:10]})'


class _Planner:
    """Runs the items against a copy of the rows. Each item sees what the earlier ones did, so two of them can change one
    row; an item that does not fit leaves the copy as it found it. Who holds a thread is judged at the end (`clash`),
    when every item has moved what it moves: the order in the file does not matter for that."""

    def __init__(self, spec: dict, rows: dict):
        self.spec = spec
        self.orig = {t: {r[TABLES[t]]: r for r in rows[t]} for t in ("applications", "emails", "review_items")}
        self.done = done_items(rows["activity_log"])
        self.creates = {i["key"] for i in spec["items"] if i["kind"] == "create"}
        self.state = {
            "rows": copy.deepcopy(self.orig),
            "created": {k: self.done[k] for k in self.creates if k in self.done},  # key -> code, or "new:key"
            "set": {},  # (code, column) -> the value an item asked for
            # a mail's columns from the file are applied once: later items must not undo what an earlier one did after
            "mails": {m for i in spec["items"] if i["key"] in self.done for m in _mails_of(i)},
            "claims": [],  # (item key, application, thread) for every thread an item puts on an application
            "released": set(),  # (application, thread) that a "link" item takes off it
        }
        self.alike: dict[str, set[str]] = {}  # new application -> the ones it was approved to stand beside
        for item in spec["items"]:
            if item["kind"] == "create":
                self.alike[self.ref(item["key"])] = {self.ref(a) for a in item.get("alike") or []}
        self.key = None  # of the item being planned
        self.ops: list[dict] = []
        self.doubts: list[str] = []

    def ref(self, name: str) -> str:
        """An application code, also for the key of a "create": its code, or "new:key" while it has none."""
        return self.done.get(name) or f"new:{name}" if name in self.creates else name

    def rows(self, table: str) -> dict:
        return self.state["rows"][table]

    # -- writing to the copy

    def add(self, table: str, key, after: dict) -> None:
        self.ops.append({"table": table, "op": "insert", "key": key, "before": None, "after": after})
        if table != "activity_log":
            self.rows(table)[key] = dict(after)

    def change(self, table: str, key, after: dict) -> None:
        row = self.rows(table)[key]
        after = {c: v for c, v in after.items() if not same(c, row.get(c), v)}
        if not after:
            return
        if table == "applications" and self.orig[table].get(key, {}).get("status_locked"):
            raise Stop(f"{key} is locked")
        self.ops.append({"table": table, "op": "update", "key": key, "before": dict(row), "after": after})
        row.update(after)

    def app(self, ref: str | None) -> str | None:
        if ref is None:
            return None
        if ref in self.creates:
            if ref not in self.state["created"]:
                raise Stop(f"the new application '{ref}' is not planned")
            return self.state["created"][ref]
        if ref not in self.rows("applications"):
            raise Stop(f"{ref}: there is no such application")
        return ref

    def expect(self, code: str, expected: dict | None) -> None:
        row = self.orig["applications"].get(code) or self.rows("applications")[code]
        for column, value in (expected or {}).items():
            if not same(column, row.get(column), value):
                self.doubts.append(f"{code}: {column} was expected to be {_show(column, value)} and is "
                                   f"{_show(column, row.get(column))}")

    def set_columns(self, code: str, columns: dict | None) -> dict:
        for column, value in (columns or {}).items():
            if not same(column, self.state["set"].setdefault((code, column), value), value):
                raise Stop(f"{code}: another item sets {column} differently")
        return dict(columns or {})

    def mail(self, mid: str, dest="keep", moved_from: str | None = None) -> dict:
        """The mail's row as it should be: inserted when missing, else only MAIL_UPDATABLE and, with `dest`, the link."""
        given = self.spec["mails"].get(mid) or {}
        row = self.rows("emails").get(mid)
        if row is None:
            if not given.get("gmail_thread_id"):
                raise Stop("a mail is not stored and the items file has no row (with gmail_thread_id) for it")
            self.add("emails", mid, {"summary_source": "rules", "needs_review": False, **given, "gmail_message_id": mid,
                                     "app_code": None if dest == "keep" else dest})
            self.state["mails"].add(mid)
            return self.rows("emails")[mid]
        if given.get("gmail_thread_id") not in (None, row["gmail_thread_id"]):
            raise Stop(f"the {_mail_name(row)} is on another thread than the items file says")
        after = {}
        if mid not in self.state["mails"]:
            after = {c: v for c, v in given.items() if c in MAIL_UPDATABLE}
            self.state["mails"].add(mid)
        if dest != "keep":
            if row.get("app_code") not in (None, dest, moved_from):
                raise Stop(f"the {_mail_name(row)} is already on {row['app_code']}")
            after["app_code"] = dest
        self.change("emails", mid, after)
        return row

    def clash(self) -> tuple[str, str] | None:
        """A thread belongs to one application, since the sync files whatever arrives on it there; only a new one and
        those its "alike" names may share it. Returns the item that would break this, and why."""
        apps, mails = self.rows("applications"), self.rows("emails")
        for key, code, thread in reversed(self.state["claims"]):  # the later of two items gives way
            if (code, thread) in self.state["released"]:
                continue  # a later item moved it on
            holders = {c for c, a in apps.items() if thread in (a.get("gmail_thread_ids") or [])}
            holders |= {m.get("app_code") for m in mails.values() if m["gmail_thread_id"] == thread}
            others = sorted(c.removeprefix("new:") for c in holders - {None, code}
                            if (c, thread) not in self.state["released"]
                            and c not in self.alike.get(code, ()) and code not in self.alike.get(c, ()))
            if others:
                return key, f"its e-mail thread is already on {', '.join(others)}"
        return None

    def threads(self, code: str, add: list[str] = (), remove: list[str] = ()) -> dict:
        have = list(self.rows("applications")[code].get("gmail_thread_ids") or [])
        kept = [t for t in have if t not in remove]
        for thread in dict.fromkeys(add):
            if thread not in kept:
                self.state["claims"].append((self.key, code, thread))
                kept.append(thread)
        return {"gmail_thread_ids": kept} if kept != have else {}

    def open_about(self, mid: str, type_: str | None = None) -> list[dict]:
        return [r for r in self.rows("review_items").values()
                if r.get("status") == "open" and type_ in (None, r["type"]) and mid in item_message_ids(r)]

    def change_app(self, code: str, columns: dict) -> None:
        row = self.rows("applications")[code]
        if any(not same(c, row.get(c), v) for c, v in columns.items()):  # who wrote is stamped on a real change only
            self.change("applications", code, {**columns, "updated_by": "user"})

    # -- one handler per kind; each returns the application its activity row belongs to

    def do_correct(self, item):
        code = self.app(item["app"])
        self.expect(code, item.get("expect"))
        mails = [self.mail(m, code) for m in item.get("mails") or []]
        columns = self.set_columns(code, item.get("set"))
        self.change_app(code, {**columns, **self.threads(code, add=[m["gmail_thread_id"] for m in mails])})
        return code

    do_status = do_correct

    def do_link(self, item):
        dest, source = self.app(item["app"]), self.app(item.get("unlink"))
        target = dest or source
        if item.get("add_threads") and not dest:
            raise Stop("threads can only be added to an application")
        if (item.get("expect") or item.get("set") or item.get("remove_threads")) and not target:
            raise Stop("it names no application to check or change")
        if target:
            self.expect(target, item.get("expect"))
        for mid in item["mails"]:
            self.mail(mid, dest, source)
        if source and source != dest:
            self.state["released"] |= {(source, t) for t in item.get("remove_threads") or []}
            self.change_app(source, self.threads(source, remove=item.get("remove_threads") or []))
        if target:
            remove = [] if source and source != dest else item.get("remove_threads") or []
            columns = self.set_columns(target, item.get("set"))
            self.change_app(target, {**columns, **self.threads(target, item.get("add_threads") or [], remove)})
        return target

    def do_create(self, item):
        new, data = f"new:{item['key']}", item["application"]
        for code, app in self.rows("applications").items():
            if code not in self.alike[new] and same_opening(data, app):
                raise Stop(f"it looks like {code.removeprefix('new:')} ({_title(app)}), which 'alike' does not list")
        # a mail that a "link" item brings over from another application is linked by that item, not here
        moved = {m for i in self.spec["items"] if i["kind"] == "link" and i["app"] == item["key"] and i.get("unlink")
                 for m in i["mails"]}
        mails = item.get("mails") or []
        threads = list(data.get("gmail_thread_ids") or [])
        for mid in mails:
            row = self.rows("emails").get(mid) or self.spec["mails"].get(mid) or {}
            if row.get("app_code") and mid not in moved:
                raise Stop(f"the {_mail_name(row)} is already on {row['app_code']}")
            if row.get("gmail_thread_id"):
                threads.append(row["gmail_thread_id"])
        threads = list(dict.fromkeys(threads))
        self.state["claims"] += [(item["key"], new, t) for t in threads]
        self.add("applications", new, {**data, "gmail_thread_ids": threads, "updated_by": "user"})
        self.state["created"][item["key"]] = new
        for column, value in data.items():
            self.state["set"][(new, column)] = value
        for mid in mails:
            if mid not in moved:
                self.mail(mid, new)
        for n, ask in enumerate(item.get("ask") or []):
            self.ask(f"{item['key']}:{n}", ask, new)
        return new

    def ask(self, ref: str, ask: dict, code: str | None) -> None:
        mid = ask["mail"]
        self.mail(mid)
        if self.open_about(mid, ask["type"]):
            return
        self.add("review_items", f"new:{ref}", {"type": ask["type"], "app_code": code, "gmail_message_id": mid,
                                                 "payload": ask["payload"], "reason": ask["reason"], "status": "open"})
        self.change("emails", mid, {"needs_review": True})

    def do_ask(self, item):
        code = self.app(item.get("app"))
        self.ask(item["key"], item, code)
        return code

    def do_close(self, item):
        code, mid = self.app(item.get("app")), item["mail"]
        if mid in self.rows("emails"):
            self.mail(mid)
        found = [r for r in self.open_about(mid, item["type"]) if str(r["id"]).isdigit()]
        if len(found) > 1 and code:  # one e-mail naming several jobs has a question for each
            company = self.rows("applications")[code].get("company")
            found = ([r for r in found if r.get("app_code") == code]
                     or [r for r in found if compare_company(company, (r.get("payload") or {}).get("company")) == SAME]
                     or found)
        if len(found) > 1:
            raise Stop(f"{len(found)} open questions of this kind are about that mail")
        if not found:
            return code
        review = found[0]
        self.change("review_items", review["id"],
                    {"status": item["status"], "resolved_at": NOW, **({"app_code": code} if code else {})})
        for other in item_message_ids(review):  # as the review page does: no later sync takes the mail up again
            row = self.rows("emails").get(other)
            if row and not self.open_about(other):
                done = {"needs_review": False}
                if row.get("summary_source") == "pending":
                    done["summary_source"] = "rules"
                self.change("emails", other, done)
        return code or review.get("app_code")


def make_plan(spec: dict, rows: dict) -> dict:
    """What applying `spec` to `rows` writes, and what it does not and why. JSON-shaped and deterministic: the apply
    computes it again and goes on only if it is the same."""
    spec = check_items(spec)
    refused: dict[str, str] = {}  # items left out because of what the whole plan would do to a thread
    reasons: dict[str, str] = {}  # the first reason found for an item: leaving one out can change what others say
    while True:
        planner = _Planner(spec, rows)
        plan = _run(planner, refused)
        for conflict in plan["conflicts"]:
            conflict["text"] = reasons.setdefault(conflict["key"], conflict["text"])
        if not (clash := planner.clash()):
            return json.loads(json.dumps(plan))
        refused[clash[0]] = reasons[clash[0]] = clash[1]


def _run(planner: _Planner, refused: dict[str, str]) -> dict:
    """One pass over the items."""
    plan = {"changes": [], "conflicts": [], "nothing": [], "done": []}
    for item in _ordered(planner.spec["items"]):
        key = planner.key = item["key"]
        if key in planner.done:
            plan["done"].append(key)
            continue
        before = copy.deepcopy(planner.state)
        planner.ops, planner.doubts = [], []
        try:
            if key in refused:
                raise Stop(refused[key])
            code = getattr(planner, f"do_{item['kind']}")(item)
            if planner.ops and planner.doubts:
                raise Stop("; ".join(planner.doubts))
        except Stop as conflict:
            planner.state = before
            ref = item.get("app") or item.get("unlink")
            app = item.get("application") or planner.orig["applications"].get(ref) or {}
            plan["conflicts"].append({"key": key, "code": app.get("app_code") or ref or "", "company": app.get("company"),
                                      "role": app.get("role"), "text": str(conflict)})
            continue
        if not planner.ops:
            plan["nothing"].append(key)
            continue
        planner.add("activity_log", None, {"app_code": code, "actor": "user", "action": "updated",
                                           "changes": {"repair": {"from": None, "to": f"{key}: {item['reason']}"}}})
        plan["changes"] += [{"item": key, "kind": item["kind"], "reason": item["reason"], **op} for op in planner.ops]
    return plan


def plan_differences(saved: dict, now: dict) -> list[str]:
    """Which rows and items make the plan computed at apply time another one than the dry run's."""
    def by_row(plan):
        out: dict = {}
        for c in plan["changes"]:
            out.setdefault((c["table"], str(c["key"]), c["item"]), []).append(c)
        return out

    a, b = by_row(saved), by_row(now)
    lines = []
    for where in sorted(set(a) | set(b)):
        if a.get(where) == b.get(where):
            continue
        table, key, item = where
        old, new = [(side.get(where) or [{}])[0].get("before") or {} for side in (a, b)]
        columns = sorted(c for c in set(old) | set(new) if old.get(c) != new.get(c))
        lines.append(f"item {item}, {table} {'' if key == 'None' else key}: "
                     + (f"changed since ({', '.join(columns)})" if old and new and columns else "planned differently"))
    lines += [f"item {c['key']}: now a conflict ({c['text']})" for c in now["conflicts"] if c not in saved["conflicts"]]
    return lines or ["the items file or the list of items already done changed"]


# ---- the report: plan -> markdown. Pure --------------------------------------------------------------------------

_SECTIONS = {"correct": "Corrections", "status": "Status changes", "create": "New applications",
             "link": "E-mails moved or linked", "close": "Questions closed", "ask": "Questions opened"}
_HIDDEN = {"updated_by", "summary_source", "confidence", "needs_review", "resolved_at", "gmail_message_id"}  # bookkeeping


def _short(value, limit: int = 300) -> str:  # the owner approves by reading: summaries and notes stay whole
    text = " ".join(str("" if value is None else value).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _show(column: str, value) -> str:
    if column == "gmail_thread_ids":
        return str(len(value or []))
    if value in (None, ""):
        return "empty"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return _short(str(value)[:16].replace("T", " ") if column in _TIMES else value)


def _label(column: str) -> str:
    return "e-mail threads" if column == "gmail_thread_ids" else column.replace("_", " ")


def _table(header: list[str], lines: list[list]) -> list[str]:
    def row(cells):
        return "| " + " | ".join(str("" if c is None else c).replace("|", "\\|").replace("\n", " ") for c in cells) + " |"

    return [row(header), row(["---"] * len(header)), *map(row, lines), ""]


def _cells(ops: list[dict], code: str | None, mails: dict, name) -> tuple[str, str]:
    """What one item changes, as the before and after of one line."""
    before, after = [], []
    for op in ops:
        table, new, old = op["table"], op["after"], op["before"] or {}
        if table == "applications":
            of = "" if op["key"] == code else f"{name(op['key'])} "
            if op["op"] == "insert":
                before.append("not listed")
                shown = {"status": "Waiting for Reply", **new}  # the column's default
                after.append("added: " + ", ".join(f"{_label(c)} {_show(c, v)}" for c, v in shown.items()
                                                  if c not in _HIDDEN | {"company", "role"}))
                continue
            for column, value in new.items():
                if column not in _HIDDEN:
                    before.append(f"{of}{_label(column)}: {_show(column, old.get(column))}")
                    after.append(f"{of}{_label(column)}: {_show(column, value)}")
        elif table == "emails":
            mail = _mail_name({**mails.get(op["key"], {}), **old, **new})
            where = f"on {name(new['app_code'])}" if new.get("app_code") else "not linked"
            if op["op"] == "insert":
                before.append(f"{mail}: not stored")
                said = f", summary: {_short(new['summary'])}" if new.get("summary") else ""
                after.append(f"{mail}: stored, {where}{said}")
                continue
            for column, value in new.items():
                if column == "app_code":
                    was = f"on {name(old['app_code'])}" if old.get("app_code") else "not linked"
                    before.append(f"{mail}: {was}")
                    after.append(f"{mail}: {where}")
                elif column not in _HIDDEN:
                    before.append(f"{mail} {_label(column)}: {_show(column, old.get(column))}")
                    after.append(f"{mail} {_label(column)}: {_show(column, value)}")
        elif table == "review_items":
            kind = (old or new)["type"].replace("_", " ")
            before.append(f"question ({kind}): open" if old else "no question")
            after.append(f"question ({kind}): closed ({new['status']})" if old
                         else f"question ({kind}): {_short(new['reason'])}")
    return "<br>".join(before) or "-", "<br>".join(after) or "internal fields only"


def render(plan: dict, spec: dict, rows: dict) -> str:
    """The dry run as its owner reads it: a table per kind of change, then everything that stays as it is."""
    spec = check_items(spec)
    apps = {a["app_code"]: a for a in rows["applications"]}
    mails = {m["gmail_message_id"]: m for m in rows["emails"]}
    mails.update({k: v for k, v in spec["mails"].items() if k not in mails})
    number = max((int(c.split("-")[1]) for c in apps), default=0)
    probable = {}
    for op in plan["changes"]:
        if op["table"] == "applications" and op["op"] == "insert":
            number += 1
            probable[op["key"]] = f"APP-{number:03d}"
            apps[op["key"]] = op["after"]

    def name(code):
        return f"probably {probable[code]} ({code.removeprefix('new:')})" if code in probable else code or ""

    by_item: dict[str, list[dict]] = {}
    for op in plan["changes"]:
        by_item.setdefault(op["item"], []).append(op)
    out = ["# Repair: dry run", "", "Nothing has been written. Each line is one approved item.", ""]
    totals = []
    for kind, title in _SECTIONS.items():
        lines = []
        for ops in by_item.values():
            if ops[0]["kind"] != kind:
                continue
            code = ops[-1]["after"]["app_code"]
            said = next(((op["before"] or op["after"]).get("payload") for op in ops if op["table"] == "review_items"), None)
            app = apps.get(code) or said or {}
            lines.append([name(code) or "-", app.get("company") or "not known", app.get("role") or "not known",
                          *_cells(ops[:-1], code, mails, name), ops[0]["reason"]])
        totals.append([title, len(lines)])
        if lines:
            out += [f"## {title} ({len(lines)})", "",
                    *_table(["Code", "Company", "Role", "Before", "After", "Reason"], lines)]
    conflicts = [[c.get("code"), c.get("company"), c.get("role"), c.get("text"), f"item {c['key']}"]
                 for c in plan["conflicts"]]
    conflicts += [[c.get("code"), c.get("company"), c.get("role"), c.get("text"), "decisions"] for c in spec["conflicts"]]
    if conflicts:
        out += [f"## Conflicts: not applied ({len(conflicts)})", "",
                *_table(["Code", "Company", "Role", "What does not fit", "Found in"], conflicts)]
    if spec["left_open"]:
        out += [f"## Left open ({len(spec['left_open'])})", "",
                *_table(["Code", "Company", "Role", "Question"],
                        [[c.get("code"), c.get("company"), c.get("role"), c.get("text")] for c in spec["left_open"]])]
    items = {i["key"]: i for i in spec["items"]}
    for part, title in (("done", "Already done"), ("nothing", "Nothing to change")):
        lines = []
        for key in plan[part]:
            ref = items[key].get("app") or items[key].get("unlink")
            app = items[key].get("application") or apps.get(ref) or {}
            lines.append([ref, app.get("company"), app.get("role"), items[key]["reason"], key])
        if lines:
            out += [f"## {title} ({len(lines)})", "", *_table(["Code", "Company", "Role", "Reason", "Item"], lines)]
    totals += [["Conflicts", len(conflicts)], ["Left open", len(spec["left_open"])], ["Already done", len(plan["done"])],
               ["Nothing to change", len(plan["nothing"])]]
    return "\n".join([*out, "## Totals", "", *_table(["Kind", "Items"], totals)])


# ---- reading ----------------------------------------------------------------------------------------------------


def read_rows(client, tables: dict = TABLES) -> dict:
    """Every row of `tables` ({name: primary key}), over anything that answers like the Supabase client."""
    return {table: export_backup.rows_of(client, table, (pk,)) for table, pk in tables.items()}


class PgTables:
    """What read_rows and export_backup ask of a client, answered by one Postgres connection, with rows shaped as
    PostgREST sends them (to_jsonb, the session in UTC). With `owner`, one person's rows and nothing else."""

    def __init__(self, conn, owner: str | None = None):
        self.conn, self.owner = conn, owner

    def table(self, name):
        return _PgSelect(self.conn, name, self.owner)

    def has_table(self, name) -> bool:
        return self.conn.execute("select to_regclass(%s) is not null", ["public." + name]).fetchone()[0]


class _PgSelect:
    def __init__(self, conn, table, owner):
        self.conn, self.name, self.owner, self.by, self.span = conn, table, owner, [], None

    def select(self, _columns):
        return self

    def order(self, column):
        self.by.append(column)
        return self

    def range(self, first, last):
        self.span = (first, last - first + 1)
        return self

    def execute(self):
        where, values = sql.SQL(""), []
        if self.owner:
            column = "id" if self.name == "users" else "user_id"
            where, values = sql.SQL("where t.{} = %s").format(sql.Identifier(column)), [self.owner]
        query = sql.SQL("select to_jsonb(t) from {} t {} order by {} offset %s limit %s").format(
            sql.Identifier(self.name), where, sql.SQL(", ").join(sql.SQL("t.{}").format(sql.Identifier(c)) for c in self.by))
        return SimpleNamespace(data=[r[0] for r in self.conn.execute(query, [*values, *self.span])])


@contextmanager
def connect(variable: str, *, write: bool):
    """One connection, one transaction on one snapshot; closing it without a commit leaves nothing behind."""
    url = os.environ.get(variable)
    if not url:
        raise Stop(f"the environment variable {variable} is not set")
    try:
        conn = psycopg.connect(url, prepare_threshold=None)  # Supabase's transaction pooler has no prepared statements
    except Exception as e:  # its message can repeat the connection string
        raise Stop(f"could not connect with the string in {variable} ({type(e).__name__})") from None
    try:
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ  # the snapshot starts after the locks
        conn.read_only = not write
        conn.execute("set local time zone 'UTC'")
        yield conn
    finally:
        conn.close()


def owner_id(conn) -> str:
    """The owner in this database. Both must hold, the role and the address, or nobody is the owner."""
    if conn.execute("select to_regclass('public.users') is null").fetchone()[0]:
        raise Stop("this database has no users table: the accounts migration (step 1) comes first")
    address = get_settings().allowed_email.strip()
    row = conn.execute("select id::text from users where role = 'owner' and email_key = public.email_key(%s)",
                       [address]).fetchone() if address else None
    if not row:
        raise Stop("no owner: users has no row with role 'owner' whose address is ALLOWED_EMAIL")
    return row[0]


def state_of(conn, owner: str) -> dict:
    state = read_rows(PgTables(conn, owner), RESTORE_TABLES)
    state["sync_state"] = [r for r in state["sync_state"] if r["key"] in SYNC_KEYS]
    return state


# ---- writing ----------------------------------------------------------------------------------------------------


def check_host(info, confirm: str | None) -> None:
    print(f"About to write to host: {info.host}")
    local = info.host in LOCAL_HOSTS and (info.hostaddr or "127.0.0.1") in ("127.0.0.1", "::1")
    if not local and confirm != info.host:
        raise Stop(f"this is not a local database: add --host-confirm {info.host} to write to it")


def lock(conn, tables) -> None:
    """Keep every writer out until the end; readers carry on."""
    conn.execute("set local lock_timeout = '20s'")
    conn.execute(sql.SQL("lock table {} in exclusive mode").format(sql.SQL(", ").join(map(sql.Identifier, tables))))


def backup(conn, folder: Path, owner: str | None = None) -> Path:
    """export_backup over this connection, read back and compared: no write without a backup that holds these rows.
    With `owner`, that person's rows only."""
    client = PgTables(conn, owner)
    try:
        had = set(folder.iterdir()) if folder.is_dir() else set()
        try:
            counts = export_backup.export(client, folder)
        except FileExistsError:  # its folder is named by the second
            time.sleep(1)
            counts = export_backup.export(client, folder)
        made = next(iter(set(folder.iterdir()) - had))
        for table, order in export_backup.tables_for(client).items():
            saved = json.loads((made / f"{table}.json").read_text(encoding="utf-8"))
            held = export_backup.rows_of(client, table, order)
            total = len(held) if owner else conn.execute(
                sql.SQL("select count(*) from {} t where to_jsonb(t) ->> 'key' is distinct from %s").format(
                    sql.Identifier(table)), [export_backup.GEMINI_KEY]).fetchone()[0]
            if not (len(saved) == counts[table] == total) or saved != held:
                raise Stop(f"the backup of {table} is not what the database holds")
    except (Exception, SystemExit) as e:
        raise Stop(f"the backup failed, nothing was written: {e}") from e
    return made


def _put(conn, table: str, values: dict, owner: str, key=None):
    """Insert a row of the owner's, or change his row with primary key `key`, typed by the table itself. Returns its
    primary key."""
    if key is None:
        values = {**values, "user_id": owner}
    names = {"t": sql.Identifier(table), "pk": sql.Identifier(TABLES[table]),
             "cols": sql.SQL(", ").join(map(sql.Identifier, values))}
    source = sql.SQL("select {cols} from jsonb_populate_record(null::{t}, %s)").format(**names)
    if key is None:
        query = sql.SQL("insert into {t} ({cols}) {source} returning {pk}").format(source=source, **names)
        return conn.execute(query, [Jsonb(values)]).fetchone()[0]
    query = sql.SQL("update {t} set ({cols}) = ({source}) where {pk} = %s and user_id = %s returning {pk}").format(
        source=source, **names)
    if conn.execute(query, [Jsonb(values), key, owner]).fetchone() is None:
        raise Stop(f"a row of {table} to be changed is gone")
    return key


def write(conn, changes: list[dict], owner: str) -> list[tuple[str, object, dict]]:
    """The planned writes, in order; applications get their codes from the owner's counter here. Returns what was
    written."""
    codes: dict[str, str] = {}
    now = conn.execute("select to_jsonb(now())").fetchone()[0]
    written = []
    for op in changes:
        table = op["table"]
        values = {c: now if v == NOW else codes.get(v, v) if c == "app_code" else v for c, v in op["after"].items()}
        if op["op"] == "insert":
            key = _put(conn, table, values, owner)
            if table == "applications":
                codes[op["key"]] = key
        else:
            key = codes.get(op["key"], op["key"]) if table == "applications" else op["key"]
            _put(conn, table, values, owner, key)
        written.append((table, key, values))
    return written


def check(before: dict, after: dict, written: list) -> None:
    """Every row is what it was plus exactly what was planned (the triggers add their own activity rows)."""
    expected = {t: {r[TABLES[t]]: dict(r) for r in before[t]} for t in ("applications", "emails", "review_items")}
    touched, notes = set(), []
    for table, key, values in written:
        if table == "activity_log":
            notes.append((key, values))
            continue
        touched.add((table, key))
        expected[table].setdefault(key, {}).update(values)
    for table, rows in expected.items():
        found = {r[TABLES[table]]: r for r in after[table]}
        if set(found) != set(rows):
            raise Stop(f"{table} does not hold the planned rows")
        for key, row in rows.items():
            skip = {"updated_at"} if (table, key) in touched else set()
            if any(not same(c, found[key].get(c), v) for c, v in row.items() if c not in skip):
                raise Stop(f"a row of {table} is not as planned")
    log = {r["id"]: r for r in after["activity_log"]}
    if any(log.get(r["id"]) != r for r in before["activity_log"]):
        raise Stop("older activity entries changed")
    if any(any(log[key].get(c) != v for c, v in values.items()) for key, values in notes):
        raise Stop("an activity entry of the repair is not as planned")


# ---- committing ------------------------------------------------------------------------------------------------


def _lost(conn) -> bool:
    try:
        conn.rollback()
        conn.execute("select 1")
        return False
    except psycopg.Error:
        return True


def apply(spec: dict, plan_file: Path, variable: str, backup_dir: Path, host_confirm: str | None) -> None:
    outside_repo(backup_dir)
    if not plan_file.is_file():
        raise Stop(f"there is no saved plan at {plan_file}: run the dry run first")
    saved = json.loads(plan_file.read_text(encoding="utf-8"))
    with connect(variable, write=True) as conn:
        check_host(conn.info, host_confirm)
        lock(conn, TABLES)
        owner = owner_id(conn)
        rows = read_rows(PgTables(conn, owner))
        plan = make_plan(spec, rows)
        if not plan["changes"] and {c["item"] for c in saved["changes"]} <= set(plan["done"]):
            print("Nothing to change: every item of this plan has been applied, or it planned nothing.")
            return
        if plan != saved:
            raise Stop("the database is not what the dry run saw, nothing was written. Run the dry run again.\n  "
                       + "\n  ".join(plan_differences(saved, plan)))
        folder = backup(conn, backup_dir, owner)
        committing = False
        try:  # anything that fails before the commit leaves nothing behind, the code counter included
            written = write(conn, plan["changes"], owner)
            check(rows, read_rows(PgTables(conn, owner)), written)
            left = state_of(conn, owner)
            committing = True
            conn.commit()
        except psycopg.Error as error:
            if committing and _lost(conn):
                raise Stop(f"the connection was lost while committing ({type(error).__name__}): whether the repair was "
                           "applied is not known. Run the dry run again: what it lists as already done was applied. If it "
                           "lists nothing as done, no row changed.") from error
            raise
    (folder / AFTER).write_text(json.dumps(left, ensure_ascii=False), encoding="utf-8")
    items = len({c["item"] for c in plan["changes"]})
    print(f"Applied {items} items ({len(plan['conflicts'])} conflicts left alone). Backup: {folder}")


# ---- restore ----------------------------------------------------------------------------------------------------


def _owned(state: dict, owner: str) -> dict:
    """The same rows, each marked as the owner's: a backup or record made before the accounts has no user_id, and then
    everything in it was his."""
    return {t: [{**r, "user_id": owner} for r in rows] for t, rows in state.items()}


def load_backup(folder: Path, owner: str) -> dict:
    """The owner's rows of a backup, whether it holds his alone or everybody's."""
    try:
        counts = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))["rows"]
        state = {t: json.loads((folder / f"{t}.json").read_text(encoding="utf-8")) for t in RESTORE_TABLES}
        people = folder / "users.json"
        users = json.loads(people.read_text(encoding="utf-8")) if people.is_file() else None
    except (OSError, ValueError, KeyError) as e:
        raise Stop(f"{folder} is not a complete backup: {e}") from e
    if any(len(state[t]) != counts.get(t) for t in state):
        raise Stop(f"{folder}: the files do not hold the rows its manifest counts")
    if users is None:
        if any("user_id" in r for rows in state.values() for r in rows):
            raise Stop(f"{folder} is not a complete backup: its rows name users and it has no users.json")
    else:
        # filtering by another database's owner would find nothing, and restoring nothing would delete everything
        if [u.get("id") for u in users if u.get("role") == "owner"] != [owner]:
            raise Stop(f"{folder}: its owner is not this database's owner. A whole database is restored with "
                       "scripts/restore_backup.py")
        state = {t: [r for r in rows if r.get("user_id") == owner] for t, rows in state.items()}
    state["sync_state"] = [r for r in state["sync_state"] if r["key"] in SYNC_KEYS]
    return _owned(state, owner)


def differences(old: dict, new: dict) -> list[str]:
    """One line per row that is in only one of two states, or not the same in both."""
    apps = {a["app_code"]: a for a in [*new["applications"], *old["applications"]]}
    lines = []
    for table, pk in RESTORE_TABLES.items():
        a, b = [{r[pk]: r for r in state[table]} for state in (old, new)]
        for key in sorted(set(a) | set(b)):
            was, becomes = a.get(key), b.get(key)
            if was == becomes:
                continue
            row = becomes or was
            what = "added" if was is None else "removed" if becomes is None else "changed (" + ", ".join(
                sorted(c for c in set(was) | set(becomes) if was.get(c) != becomes.get(c))) + ")"
            app = apps.get(row.get("app_code"))
            about = f" [{row['app_code']} {_title(app)}]" if app else ""
            if table == "emails":
                about += f" {_mail_name(row)}"
            lines.append(f"{table} {'' if table == 'emails' else key}: {what}{about}")
    return lines


def _replace(conn, target: dict, owner: str) -> None:
    conn.execute("alter table applications disable trigger user")  # they would stamp updated_at and log the insert
    for table in ("review_items", "emails", "activity_log", "applications"):
        conn.execute(sql.SQL("delete from {} where user_id = %s").format(sql.Identifier(table)), [owner])
    conn.execute("delete from sync_state where user_id = %s and key = any(%s)", [owner, list(SYNC_KEYS)])
    for table in ("applications", "emails", "activity_log", "review_items", "sync_state"):
        if rows := target[table]:
            names = {"t": sql.Identifier(table), "cols": sql.SQL(", ").join(map(sql.Identifier, rows[0]))}
            conn.execute(sql.SQL("insert into {t} ({cols}) overriding system value "
                                 "select {cols} from jsonb_populate_recordset(null::{t}, %s)").format(**names),
                         [Jsonb(rows)])
    conn.execute("alter table applications enable trigger user")


def _wind_back_codes(conn, folder: Path, owner: str) -> None:
    """The owner's code counter as the backup has it, and never below a code in use: codes the repair handed out and the
    restore took away are free again. A backup from before the accounts has no counter: the highest code in use then."""
    saved = folder / "app_code_counters.json"
    was = next((r["last_number"] for r in json.loads(saved.read_text(encoding="utf-8")) if r.get("user_id") == owner),
               0) if saved.is_file() else 0
    conn.execute(
        "insert into app_code_counters (user_id, last_number) select %(owner)s::uuid, greatest(%(was)s::int, "
        "coalesce(max(substr(app_code, 5)::int), 0)) from applications "
        "where user_id = %(owner)s::uuid and app_code ~ '^APP-[0-9]{1,9}$' "
        "on conflict (user_id) do update set last_number = excluded.last_number", {"owner": owner, "was": was})


def restore(folder: Path, variable: str, *, write_it: bool, discard: bool, backup_dir: Path | None,
            host_confirm: str | None) -> None:
    if write_it:  # the state before the restore is backed up, by default beside the backup that is restored
        outside_repo(backup_dir or folder.parent)
    with connect(variable, write=write_it) as conn:
        if write_it:
            check_host(conn.info, host_confirm)
            lock(conn, RESTORE_TABLES)
        owner = owner_id(conn)
        target = load_backup(folder, owner)
        current = state_of(conn, owner)
        changes = differences(current, target)
        if not changes:
            print("Nothing to restore: the database already matches the backup.")
            return
        print(f"Restoring {folder} would change {len(changes)} rows:", *changes, sep="\n  ")
        record = folder / AFTER
        later = differences(_owned(json.loads(record.read_text(encoding="utf-8")), owner),
                            current) if record.is_file() else None
        if later:
            print(f"{len(later)} rows were added or changed after the repair and would be lost:", *later, sep="\n  ")
        elif later is None:
            print("This folder has no record of what the repair left behind, so any of these may be a later change.")
        if not write_it:
            print("Nothing was written. Add --apply to restore.")
            return
        if later != [] and not discard:
            raise Stop("nothing was written. To give those changes up, add --discard-later-changes")
        saved = backup(conn, backup_dir or folder.parent, owner)
        committing = False
        try:
            _replace(conn, target, owner)
            _wind_back_codes(conn, folder, owner)
            if differences(state_of(conn, owner), target):
                raise Stop("the rows after restoring are not the backup's, nothing was changed")
            committing = True
            conn.commit()
        except psycopg.Error as error:
            if committing and _lost(conn):
                raise Stop(f"the connection was lost while committing ({type(error).__name__}): whether the backup was "
                           "restored is not known. Run --restore again without --apply: it says whether rows still differ. "
                           f"The state before is in {saved}") from error
            raise
    print(f"Restored. The state before this restore is in {saved}")


# ---- command line -----------------------------------------------------------------------------------------------


def dry_run(spec: dict, out: Path, variable: str | None) -> None:
    outside_repo(out)
    if variable:
        with connect(variable, write=False) as conn:
            rows = read_rows(PgTables(conn, owner_id(conn)))
    else:
        from app.db import owner_db

        try:
            client = owner_db()
        except RuntimeError as e:
            raise Stop(str(e)) from e
        rows = read_rows(ReadOnly(client))
    plan = make_plan(spec, rows)
    out.mkdir(parents=True, exist_ok=True)
    (out / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "dry-run.md").write_text(render(plan, spec, rows), encoding="utf-8")
    print(f"Dry run: {len({c['item'] for c in plan['changes']})} items to apply, {len(plan['conflicts'])} conflicts, "
          f"{len(plan['done'])} already done, {len(plan['nothing'])} with nothing to change.\n"
          f"Report: {out / 'dry-run.md'}\nPlan: {out / 'plan.json'}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Apply or take back approved corrections. A dry run unless --apply.")
    parser.add_argument("--items", type=Path, help="private JSON of the approved items")
    parser.add_argument("--out", type=Path, help="dry run: folder for dry-run.md and plan.json")
    parser.add_argument("--apply", action="store_true", help="write (without it nothing is written)")
    parser.add_argument("--plan", type=Path, help="apply: the plan.json of the dry run")
    parser.add_argument("--database-url-env", metavar="NAME", help="environment variable with the connection string")
    parser.add_argument("--backup-dir", type=Path, help="apply, restore: where the backup goes")
    parser.add_argument("--host-confirm", metavar="HOST", help="needed to write to a database that is not local")
    parser.add_argument("--restore", type=Path, metavar="BACKUP_FOLDER")
    parser.add_argument("--discard-later-changes", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.restore:
            if not args.database_url_env:
                parser.error("--restore needs --database-url-env")
            restore(args.restore, args.database_url_env, write_it=args.apply, discard=args.discard_later_changes,
                    backup_dir=args.backup_dir, host_confirm=args.host_confirm)
            return 0
        if not args.items:
            parser.error("--items is needed")
        try:
            spec = check_items(json.loads(outside_repo(args.items).read_text(encoding="utf-8-sig")))
        except (OSError, ValueError) as e:
            raise Stop(f"the items file cannot be read: {e}") from e
        if args.apply:
            if not (args.plan and args.database_url_env and args.backup_dir):
                parser.error("--apply needs --plan, --database-url-env and --backup-dir")
            apply(spec, args.plan, args.database_url_env, args.backup_dir, args.host_confirm)
        else:
            if not args.out:
                parser.error("a dry run needs --out")
            dry_run(spec, args.out, args.database_url_env)
    except Stop as e:
        print(f"STOPPED: {e}", file=sys.stderr)
        return 1
    except psycopg.Error as e:
        print(f"STOPPED, rolled back, nothing changed: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")  # company names a Windows console cannot show must not stop a run
    raise SystemExit(main())
