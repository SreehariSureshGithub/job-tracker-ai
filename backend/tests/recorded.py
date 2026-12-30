"""Every database statement the app makes during a test, and the rule each one must keep: on a personal table it names exactly one person.

Two places report here, each the lowest one that sees every statement of its kind: the in-memory database when a statement is executed
(people_db.py), and the HTTP client in front of PostgREST when a request leaves it (accounts_support.py). Neither depends on how the app
builds its statements, so a new way round the app's own store is seen too. conftest.py fails the test in which a statement broke the rule.
"""
import json
import sys
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

PERSONAL = ("applications", "emails", "activity_log", "review_items", "ai_usage", "sync_state")
SYSTEM = ("users", "sessions", "sign_ins", "app_code_counters")
FUNCTIONS = {"delete_person": "p_user"}  # the only ones the app may call, and the argument that names the one person

# Repository files that may touch personal tables without a person, and why. Nothing of the app is on this list.
ALLOWED_PLACES = {"scripts/export_backup.py": "a backup holds everybody's rows"}

_KEYS = {"applications": "user_id,app_code", "emails": "user_id,gmail_message_id", "sync_state": "user_id,key"}  # met without on_conflict
_BACKEND = Path(__file__).resolve().parents[1]
_lock = threading.Lock()
statements = []  # of the running test
totals = {"personal": 0, "system": 0, "broken": 0}  # of the whole run
_excused = []  # reasons now in force: see `unscoped`


@dataclass(frozen=True)
class Statement:
    op: str  # select, insert, upsert, update, delete, call
    table: str
    people: tuple = ()  # the user ids it is limited to, or writes
    filters: tuple = ()  # the columns it filters on
    problem: str | None = None  # why it breaks the rule
    place: str = "?"  # the file of the repository that made it

    def __str__(self):
        return f"{self.op} {self.table} from {self.place}: {self.problem or 'fine'}"


def problem_of(op, table, *, people_filtered=(), rows=(), on_conflict=None, columns="*"):
    """Why this statement breaks the rule, or None. `people_filtered`: the values of its `user_id = ...` filters."""
    if op == "call":
        if table not in FUNCTIONS:
            return "a function in the database is called, which no filter reaches"
        return None if len(people_filtered) == 1 and people_filtered[0] else "it does not say whom the function is for"
    if table not in PERSONAL:
        return None if table in SYSTEM else "a table nobody has said anything about"
    if op in ("select", "update", "delete"):
        if not people_filtered or not all(people_filtered):
            return "it does not say whose rows"
        if len(set(people_filtered)) > 1:
            return "it names two people"
    if op == "select" and "(" in str(columns or ""):
        return "it reads another table through a link"
    if op == "update" and any("user_id" in r for r in rows):
        return "it changes whose row it is"
    if op in ("insert", "upsert"):
        named = {r.get("user_id") for r in rows}
        if not rows or None in named or "" in named:
            return "a new row does not say whose it is"
        if len(named) > 1:
            return "it writes rows of two people"
    if op == "upsert" and "user_id" not in [c.strip() for c in (on_conflict or _KEYS.get(table, "id")).split(",")]:
        return "it can meet a row of somebody else"
    return None


def _place():
    """The nearest file of app/ or scripts/ that is not the database layer itself."""
    frame, nearest = sys._getframe(2), None
    while frame is not None:
        try:
            rel = Path(frame.f_code.co_filename).relative_to(_BACKEND).as_posix()
        except ValueError:
            rel = ""
        if rel.startswith(("app/", "scripts/")):
            nearest = nearest or rel
            if rel not in ("app/user_db.py", "app/db.py", "app/demo/store.py"):
                return rel
        frame = frame.f_back
    return nearest or "?"


def report(op, table, *, people_filtered=(), filters=(), rows=(), on_conflict=None, columns="*"):
    problem, place = problem_of(op, table, people_filtered=people_filtered, rows=rows, on_conflict=on_conflict, columns=columns), _place()
    if _excused or place in ALLOWED_PLACES:
        problem = None
    people = tuple(dict.fromkeys(people_filtered or [r.get("user_id") for r in rows]))
    st = Statement(op, table, tuple(str(p) for p in people if p), tuple(filters), problem, place)
    with _lock:
        statements.append(st)
        totals["personal" if table in PERSONAL else "system"] += 1
        totals["broken"] += problem is not None
    return st


def broken():
    with _lock:
        return [s for s in statements if s.problem]


def clear():
    with _lock:
        statements.clear()


def on_purpose():
    """The test itself made the broken statements so far, to see what happens: neither it nor the run is to fail for them."""
    with _lock:
        totals["broken"] -= sum(s.problem is not None for s in statements)
        statements.clear()


@contextmanager
def unscoped(reason):
    """For a test of a script that works on everybody's rows. The reason is not optional."""
    assert reason.strip()
    _excused.append(reason)
    try:
        yield
    finally:
        _excused.pop()


@contextmanager
def since():
    """The statements made in the block, as a list that is filled when it ends."""
    start, out = len(statements), []
    yield out
    with _lock:
        out.extend(statements[start:])


def of_call(name, given):
    """Report the call of a function in the database with these arguments."""
    who = given.get(FUNCTIONS.get(name, ""))
    return report("call", name, people_filtered=[who] if who else [])


# ---- one PostgREST request -------------------------------------------------------------------------------------------

_OPS = {"GET": "select", "HEAD": "select", "PATCH": "update", "DELETE": "delete", "PUT": "upsert"}
_NOT_FILTERS = {"select", "order", "limit", "offset", "on_conflict", "columns"}


def of_request(request):
    """Report the statement that this HTTP request to PostgREST is. For the client's `request` hook."""
    parts = [p for p in request.url.path.split("/") if p]
    if parts and parts[0] == "rpc":
        given = json.loads(request.content) if request.content else dict(request.url.params)
        return of_call(parts[-1], given)
    params = list(request.url.params.multi_items())
    op = _OPS.get(request.method) or ("upsert" if "resolution=" in request.headers.get("prefer", "") else "insert")
    rows = []
    if request.method in ("POST", "PATCH", "PUT") and request.content:
        body = json.loads(request.content)
        rows = body if isinstance(body, list) else [body]
    return report(op, parts[-1] if parts else "", rows=rows, on_conflict=dict(params).get("on_conflict"), columns=dict(params).get("select", "*"),
                  people_filtered=[v[3:] if v.startswith("eq.") else "" for k, v in params if k == "user_id"],
                  filters=[k for k, _ in params if k not in _NOT_FILTERS])
