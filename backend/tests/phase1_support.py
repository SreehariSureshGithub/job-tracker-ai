"""Shared by tests/test_phase1_*.py: the anonymised answer key, an in-memory database, a fake mailbox and a counting AI.

The database is the REAL `sync.SupabaseStore` over an in-memory Supabase client, not a hand-written fake store, so these
tests do not depend on what the store's methods are called. On top of the demo's client it enforces the constraints of
the live schema (checks, NOT NULL, foreign keys), counts writes, and can "kill the process" after any one of them.
"""
import copy
import html as html_lib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from postgrest.exceptions import APIError
from test_ai import FakeClient, service
from test_sync import FakeSource, gmail_verdict

from app import sync
from app.constants import PLATFORMS, STATUSES
from app.demo.store import DemoDB, Query
from app.gmail import MailBody, MailMeta

ME = "Alex Morgan <me@example.com>"
NOW = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)  # a Thursday
MAIL_AT = "2026-12-09T09:00:00+00:00"

# ---- the answer key --------------------------------------------------------------------------------------------------

KEY = json.loads((Path(__file__).parent / "fixtures" / "email_templates.json").read_text(encoding="utf-8"))["emails"]
for _job in (j for f in KEY for j in f["expected"]["jobs"] if j["company"]):
    _job["company"] = _job["company"].split("|")[0].strip()  # ruling 34 is younger than the key: a name is saved without its slogan
FIX = {f["name"]: f for f in KEY}
_FIXED_LAYOUTS = ("li_", "indeed_", "naukri_", "bayt_", "workable_")
FIXED = [f for f in KEY if f["expected"]["template"].startswith(_FIXED_LAYOUTS)]  # the brief's 19
OTHER = [f for f in KEY if f not in FIXED]  # the brief's 15
UNTEMPLATED = {"untemplated", "bounce"}
TEMPLATED = [f for f in KEY if f["expected"]["template"] not in UNTEMPLATED]

by_name = dict(argvalues=KEY, ids=lambda f: f["name"])


def at(f):
    return datetime.fromisoformat(f["received_at"].replace("Z", "+00:00"))


def do_extract(f, **over):
    """mail_templates.extract on a fixture. Imported here so that a missing module fails the test, not the collection."""
    from app.mail_templates import extract

    f = {**f, **over}
    return extract(f["sender"], f["subject"], f["text"], f["html"] or None, received_at=at(f))


def do_read(f, **over):
    from app.intake import read_mail

    f = {**f, **over}
    return read_mail(f["sender"], f["subject"], f["text"], f["html"] or None, received_at=at(f),
                     on_tracked_thread=bool(f.get("on_tracked_thread")))


FIELDS = ("event", "company", "role", "location")


def got_job(j, fields=FIELDS):
    return {k: getattr(j, k) for k in fields}


def job_errors(jobs, expected, fields=FIELDS):
    """What is not exactly right, as readable lines; [] when every job and field matches, in order."""
    out = []
    if len(jobs) != len(expected):
        out.append(f"{len(jobs)} job(s) instead of {len(expected)}")
    for n, (j, want) in enumerate(zip(jobs, expected)):
        out += [f"job {n + 1} {k}: got {getattr(j, k)!r}, want {want[k]!r}" for k in fields if getattr(j, k) != want[k]]
    return out


def score(fixtures, check):
    """Run `check(fixture) -> list of problems` over all of them. Returns (number right, a report line per fixture)."""
    right, lines = 0, []
    for f in fixtures:
        try:
            problems = check(f)
        except Exception as e:  # one crash is one wrong fixture; the rest still count
            problems = [f"{type(e).__name__}: {e}"]
        right += not problems
        lines.append(f"  {'ok  ' if not problems else 'FAIL'} {f['name']}" + "".join(f"\n         {p}" for p in problems))
    return right, "\n".join([f"score: {right} of {len(fixtures)}", *lines])


# classification (what is stored) -> the event it stands for, when a reading names no job
_EVENT_OF = {"Application Confirmation": "applied", "Auto-ack": "acknowledged", "Rejection": "rejected", "Assessment": "assessment",
             "Interview": "interview", "Recruiter Reply": "message"}


def event_of(reading):
    """The one event a Reading reports: bounce / ignore win, then the job's event, then what the classification means."""
    if reading.bounce:
        return "bounce"
    if reading.ignore:
        return "ignore"
    if reading.jobs:
        return reading.jobs[0].event
    return _EVENT_OF.get(reading.classification.classification, reading.classification.classification)


def expected_events(f):
    if f["name"] == "bounce":
        return {"bounce"}
    if f["expected"]["template"] in ("ignored", "bayt_digest"):
        return {"ignore"}
    if f["name"] == "unverified_interview":  # the key lists no job; the wording is an interview / task invitation
        return {"interview", "assessment"}
    return {f["expected"]["jobs"][0]["event"]}


# ---- changing a fixture ----------------------------------------------------------------------------------------------


def substitute(f, pairs):
    """The same e-mail about other companies / roles / places: replaced in the subject, sender, text, HTML and key.
    All at once (longest first), so a replacement is never replaced again."""
    pairs = {k: v for k, v in pairs.items() if k}

    def swap(s, esc):
        if not s or not pairs:
            return s
        table = {esc(k): esc(v) for k, v in pairs.items()}
        rx = re.compile("|".join(re.escape(k) for k in sorted(table, key=len, reverse=True)))
        return rx.sub(lambda m: table[m.group(0)], s)

    def same(s):
        return s

    def as_html(s):
        return html_lib.escape(s, quote=False)

    out = copy.deepcopy(f)
    for k in ("sender", "subject", "text"):
        out[k] = swap(f[k], same)
    display, _, addr = out["sender"].rpartition(" <")
    if re.search(r'[,;:()@]', display):  # as a mailer writes such a name, or the header would not parse
        out["sender"] = f'"{display}" <{addr}'
    out["html"] = swap(f["html"], as_html)
    for j in out["expected"]["jobs"]:
        for k in ("company", "role", "location"):
            j[k] = pairs.get(j[k], j[k])
    return out


# The day each confirmation says you applied; the other layouts state none, or a day without a year.
APPLIED_ON = {"li_sent_1": "2026-12-09", "li_sent_2": "2026-12-08", "li_sent_3": "2026-12-07", "li_sent_4": "2026-12-08",
              "naukri_summary_15": "2026-11-20", "naukri_summary_16": "2026-12-10"}


def stated(f, day):
    """The same confirmation saying you applied on `day` (ISO), or not saying when (None)."""
    d = day and datetime.fromisoformat(day)
    linkedin = f"Applied on {d:%B} {d.day}, {d.year}" if d else ""
    naukri = f"On {d.day} {d:%b} {d.year}" if d else ""
    out, n = dict(f), 0
    for part in ("text", "html"):
        out[part], a = re.subn(r"Applied on [A-Z][a-z]+ \d+, \d{4}", linkedin, f[part] or "")
        out[part], b = re.subn(r"\bOn \d+ [A-Z][a-z]{2} \d{4}", naukri, out[part])
        n += a + b
    assert n, f"{f['name']} states no date: fix the test"
    return out


def rows_of(html):
    """(start, end) of every <tr>...</tr>, outer and inner."""
    stack, out = [], []
    for m in re.finditer(r"<(/?)tr\b[^>]*>", html, re.I):
        if not m.group(1):
            stack.append(m.start())
        elif stack:
            out.append((stack.pop(), m.end()))
    return sorted(out)


def without_row(html, needle):
    """The HTML without the innermost table row holding `needle` (its first occurrence that is inside a row)."""
    for m in re.finditer(re.escape(needle), html):
        around = [r for r in rows_of(html) if r[0] <= m.start() and m.end() <= r[1]]
        if around:
            a, b = max(around)  # the innermost starts last
            return html[:a] + html[b:]
    raise AssertionError(f"no table row holds {needle!r}: fix the test")


# ---- the database ----------------------------------------------------------------------------------------------------


class Killed(BaseException):
    """The process dies here. A BaseException, so no `except Exception` in the sync can carry on after it."""


_CHECKS = {
    "applications": {"platform": set(PLATFORMS), "status": set(STATUSES), "updated_by": {"claude", "app", "user"}},
    "emails": {"classification": {"Rejection", "Interview", "Assessment", "Recruiter Reply", "Auto-ack", "Application Confirmation",
                                  "Irrelevant", "Unknown", None},
               "summary_source": {"ai", "rules", "pending"}, "direction": {"in", "out", None}},
    "review_items": {"type": {"unmatched_email", "blocked_status_change", "conflict", "new_application"},
                     "status": {"open", "approved", "dismissed", "reassigned"}},
}
_NOT_NULL = {"applications": ("date_applied", "company", "role", "last_update_date", "gmail_thread_ids"),
             "emails": ("gmail_message_id", "gmail_thread_id"), "review_items": ("payload",)}
_FOREIGN = {"emails": {"app_code": ("applications", "app_code")},
            "review_items": {"app_code": ("applications", "app_code"), "gmail_message_id": ("emails", "gmail_message_id")}}


def _refuse(message, code):
    raise APIError({"message": message, "code": code})


class _Query(Query):
    def contains(self, col, val):
        def ok(r):
            have = r.get(col)
            if isinstance(val, dict):
                return isinstance(have, dict) and all(have.get(k) == v for k, v in val.items())
            return set(val) <= set(have or [])

        self.filters.append(ok)
        return self

    def overlaps(self, col, val):
        self.filters.append(lambda r: bool(set(val) & set(r.get(col) or [])))
        return self

    def eq(self, col, val):
        if "->>" in col:  # a key inside a jsonb column
            base, key = col.split("->>")
            self.filters.append(lambda r: str((r.get(base) or {}).get(key)) == str(val))
            return self
        return super().eq(col, val)

    def execute(self):
        if self.op != "select":
            self.db.before_write(self.name)
        backup = copy.deepcopy(self.db.tables) if self.op != "select" else None
        try:
            res = super().execute()
            if self.op != "select":
                for row in self.db.tables[self.name]:
                    self._check(row)
        except APIError:
            if backup is not None:  # a refused statement changes nothing
                self.db.tables = backup
            raise
        return res

    def _check(self, row):
        json.dumps(row)  # what is not JSON cannot be sent to PostgREST at all
        for col, allowed in _CHECKS.get(self.name, {}).items():
            if row.get(col) not in allowed:
                _refuse(f"{self.name}.{col} = {row.get(col)!r} violates its check constraint", "23514")
        for col in _NOT_NULL.get(self.name, ()):
            if row.get(col) is None:
                _refuse(f"null value in {self.name}.{col}", "23502")
        if self.name == "review_items" and (row["status"] == "open") != (row.get("resolved_at") is None):
            _refuse("review_items_resolved_consistent", "23514")
        for col, (table, key) in _FOREIGN.get(self.name, {}).items():
            if row.get(col) is not None and not any(r[key] == row[col] for r in self.db.tables[table]):
                _refuse(f"{self.name}.{col} = {row[col]!r} is not in {table}", "23503")


class MemDB(DemoDB):
    def __init__(self, apps=()):
        rows = [copy.deepcopy(a) for a in apps]
        seq = max([int(a["app_code"].split("-")[1]) for a in rows] or [0])
        super().__init__({t: [] for t in ("applications", "emails", "review_items", "activity_log", "ai_usage", "sync_state")}, seq, {})
        self.tables["applications"] = rows
        self.writes = 0
        self.kill_after = None  # die instead of making write number kill_after + 1

    def table(self, name):
        super().table(name)  # unknown table: the usual error
        return _Query(self, name)

    def before_write(self, table):
        if self.kill_after is not None and self.writes >= self.kill_after:
            raise Killed(f"killed before write {self.writes + 1} ({table})")
        self.writes += 1

    # -- reading it back
    @property
    def apps(self):
        return {a["app_code"]: a for a in self.tables["applications"]}

    @property
    def emails(self):
        return {e["gmail_message_id"]: e for e in self.tables["emails"]}

    @property
    def reviews(self):
        return self.tables["review_items"]

    @property
    def open_reviews(self):
        return [r for r in self.reviews if r["status"] == "open"]

    def dump(self):
        """Every stored value as text: for "this must not be stored anywhere"."""
        return json.dumps(self.tables, ensure_ascii=False)

    def snapshot(self):
        """Everything a second run could change, except the sync's own cursor."""
        return copy.deepcopy({t: rows for t, rows in self.tables.items() if t not in ("sync_state", "ai_usage")})


def tracked(n, company, role="AI Engineer", *, status="Waiting for Reply", applied="2026-12-08", last=None, platform="LinkedIn", threads=(),
            contact=None, locked=False, by="app", **kw):
    """An application row as the database holds it. `n` is the number in APP-00n."""
    code = f"APP-{n:03d}"
    return {
        "app_code": code, "date_applied": applied, "company": company, "role": role, "location": None, "platform": platform,
        "job_ref": None, "contact": contact, "status": status, "last_update_date": last or applied, "latest_reply_summary": None,
        "notes": None, "gmail_thread_ids": list(threads), "follow_up_count": 0, "last_follow_up_date": None, "status_locked": locked,
        "updated_by": by, "interview_at": None, "created_at": f"{applied}T05:00:00+00:00", "updated_at": f"{applied}T05:00:{n % 60:02d}+00:00", **kw,
    }


# ---- the mailbox -----------------------------------------------------------------------------------------------------


def msg(mid, frm, subject, text=None, html=None, *, thread=None, at=MAIL_AT, labels=("INBOX",), to=ME, files=(), auth="pass", snippet=None):
    """One message. `snippet` defaults to the start of the text, as Gmail does it."""
    meta = MailMeta(mid, thread or f"t-{mid}", frm, subject, datetime.fromisoformat(at.replace("Z", "+00:00")), list(labels),
                    to_header=to, auth_results=gmail_verdict(frm, auth) if auth else "")
    if snippet is None:
        snippet = " ".join((text or re.sub(r"<[^>]+>", " ", html or "")).split())[:180]
    meta.snippet = snippet  # set after construction: the field does not exist before phase 1
    return meta, MailBody(text=text, html=html or None, attachments=list(files))


def fixture_msg(f, mid=None, **kw):
    kw = {"at": f["received_at"], **kw}
    return msg(mid or f["name"], f["sender"], f["subject"], f["text"], f["html"], **kw)


def sent_msg(mid, to, subject, text="Please find my CV attached.", *, files=("Alex_Morgan_CV.pdf",), **kw):
    return msg(mid, ME, subject, text, to=to, labels=("SENT",), files=files, **kw)


class Mailbox(FakeSource):
    """FakeSource whose messages also have an HTML part."""

    def __init__(self, mails):
        self.mails = {m.id: (m, body) for m, body in mails}
        self.queries, self.fetched, self.metadata_calls = [], [], []

    def list_refs(self, query):
        both = self.mails
        self.mails = {i: (m, None, None) for i, (m, _) in both.items()}
        try:
            return super().list_refs(query)
        finally:
            self.mails = both

    def fetch_full(self, ids):
        self.fetched.extend(ids)
        return {i: self.mails[i] for i in ids if i in self.mails}


# ---- the AI ----------------------------------------------------------------------------------------------------------


class _Obedient(FakeClient):
    """Always gives the same answer and keeps every prompt it was sent."""

    def __init__(self, answer):
        super().__init__([])
        self.answer = answer

    def generate(self, prompt, schema=None):
        self.outcomes = [self.answer]
        return super().generate(prompt, schema)


def counting_ai(classification="Interview", confidence=0.99, summary="They invite you.", action="Reply"):
    """An AI with quota to spare whose answer, if anybody asks and believes it, does harm. `.client.prompts` counts calls."""
    svc, _, _ = service([], now=NOW.timestamp(), names=("alex", "morgan"))
    svc.client = _Obedient(json.dumps({"classification": classification, "confidence": confidence, "summary": summary,
                                       "action_needed": action, "interview_datetime": None}))
    return svc


# ---- running it ------------------------------------------------------------------------------------------------------


def requisitions(app):
    """The requisition numbers an application row states, in its reference ("H10475", "Oracle Recruiting req. 12345") or its role. Never in
    the notes: a phone number or a salary there is not one. Digits behind letters in a role ("AS9100") are a standard (ruling 41). Nor is the
    number in a LinkedIn link: see postings()."""
    said = re.findall(r"\b[a-z]{0,4}-?\d{3,}", re.sub(r"\S*linkedin\.com/\S*", " ", str(app.get("job_ref") or "").lower()))
    said += [n for n in re.findall(r"(?<![A-Za-z])\d{4,}", app.get("role") or "") if not re.fullmatch(r"(19|20)\d\d", n)]
    return {re.sub(r"\W", "", n) for n in said}


def postings(app):
    """LinkedIn's own job numbers in the link an application row holds (ruling 47)."""
    return set(re.findall(r"linkedin\.com/(?:comm/)?jobs/view/(\d+)", str(app.get("job_ref") or "")))


def created_twice(db, before):
    """Ruling 29: each application added since `before` (rows or codes) that is another one's job, by company and role or by requisition number.
    Two different LinkedIn job numbers are two jobs, whatever they are called (ruling 47)."""
    from app.matcher import SAME, compare_company, compare_role

    old = {a if isinstance(a, str) else a["app_code"] for a in before}
    out = []
    for a in (a for c, a in db.apps.items() if c not in old):
        for b in db.apps.values():
            if b["app_code"] in old or b["app_code"] < a["app_code"]:  # every pair once
                names = compare_company(a["company"], b["company"]) == SAME and compare_role(a["role"], b["role"]) == SAME
                if postings(a) and postings(b) and not postings(a) & postings(b):
                    names = False
                if names or requisitions(a) & requisitions(b):
                    out.append(f"{a['app_code']} {a['company']} | {a['role']} is {b['app_code']} {b['company']} | {b['role']}")
    return out


def run_sync(db, mails, *, ai=None, now=NOW):
    """One whole sync. Fails the test when an e-mail raised inside it (the sync only turns that into a warning), and when it added an
    application that was already there: that must hold after every sync of every test."""
    before = list(db.apps)
    source = mails if isinstance(mails, Mailbox) else Mailbox(mails)
    events = list(sync.run_sync(sync.SupabaseStore(db), source, own_address="me@example.com", now=now, ai=ai))
    assert events[-1]["type"] == "done", events[-1]
    assert not [e for e in events if e["type"] == "warning"], events
    assert not created_twice(db, before)
    return events[-1]


def new_apps(db, before):
    """Applications that were not there in `before` (a list of rows or codes)."""
    old = {a if isinstance(a, str) else a["app_code"] for a in before}
    return [a for c, a in db.apps.items() if c not in old]


def items_for(db, mid, *, only_open=True):
    """Review items about one e-mail, including the 2nd and later ones that can only name it in the payload."""
    return [r for r in (db.open_reviews if only_open else db.reviews)
            if r["gmail_message_id"] == mid or (r["payload"] or {}).get("source_message_id") == mid]


def draft_of(item):
    return (item["payload"] or {}).get("draft") or {}


def unchanged(db, before):
    """The applications given in `before` are exactly as they were, and there are no others."""
    return {a["app_code"]: a for a in before} == db.apps
