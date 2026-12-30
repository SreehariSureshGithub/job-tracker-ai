"""What one incoming e-mail does to the tracker: which applications it is about, what may be written, what to ask.

sync.py fetches, reads and stores; every per-job decision is here. Application writes happen here, first. The e-mail
row and the review items are stored by the caller, in that order, so that a run cut short does the e-mail again.

How much a reading may do:
- a complete template from a verified sender (or on a tracked thread) may attach, change a status and create;
- a known sender's unexpected layout may only ask;
- words (rules or AI) may act on an application they are tied to by thread, contact or company domain, and otherwise
  ask. From a sender nothing tracked points to, they only ask;
- a verified sender whose own domain is the company the mail names (trust.own_domain_company) is no such stranger. It
  speaks for that company only: it acts on no other company's application, and a job that is not on the list is
  proposed, never added.
"""
import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any

from . import folding, unsure, zone
from .ai import AiResult
from .classifier import HUMAN_REPLY_CLASSES, STATUS_FOR_CLASS, Classification, asking_sentence
from .emails_repo import item_message_id
from .gmail import MailMeta
from .intake import ACTION_EVENTS, CLASS_EVENT, CONFIRMING_EVENTS, EVENT_CLASS, Reading, platform_of, stated_name
from .mail_templates import JobEvent
from .mail_text import mask_codes, summarize
from .matcher import (
    CONFIRM_DAYS, DIFFERENT, SAME, Index, JobMatch, Match, app_requisitions, compare_company, compare_role, confirms, domain_of, index_app,
    is_placeholder_company, is_platform_sender, match_email, match_job, norm_company, norm_text, other_number,
    other_posting, posting_to_fill, postings, prefilter, named_alike, requisitions, role_matches, split_from,
)
from .noise import is_delivery_notice
from .schemas import SHORT_TEXT
from .senders import sender_is_human
from .status_rules import APPLY, REVIEW, decide_status, needs_status_actor
from .trust import interview_time_is_plausible, own_domain_company, sender_verified

LINKABLE = HUMAN_REPLY_CLASSES | {"Application Confirmation", "Auto-ack"}
_CONFIRMING = ("Application Confirmation", "Auto-ack")
_NEWS = ("Rejection", "Interview", "Assessment")  # what moves an application, so it has to be the right one
_PROPOSABLE = (*_CONFIRMING, *_NEWS)  # words that are about one application of yours
_STRONG_LINKS = ("thread", "contact_email", "contact_domain", "company_domain")  # what an unknown sender needs to write
_JOB_BOARDS = ("LinkedIn", "Indeed", "Naukrigulf", "Bayt")  # their unrecognised mail is mostly notifications
_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_TOLD = ("rejected", "interview", "assessment", "reminder", "message")  # news or a task: said in our own words
_SUMMARY_MAX = 280
_VIDEO = re.compile(r"\b(video|one[- ]?way|on[- ]?demand|(pre[- ]?)?recorded)([- ]video)?[- ]interviews?\b", re.I)
_GREETING_LINES = re.compile(r"^((hi|hello|dear|hey|greetings|good (morning|afternoon|evening))\b[^\n.!?]{0,60}\n\s*)+", re.I)
_NO_ROLE = "not stated in email"  # what a row holds when no e-mail named the role


def local_date(dt: datetime) -> date:
    return dt.astimezone(zone.current()).date()


@dataclass
class Item:
    type: str
    app_code: str | None
    payload: dict[str, Any]
    reason: str


@dataclass
class Filed:
    app_code: str | None = None  # what the e-mail row is linked to
    summary: str = ""  # what the e-mail row says: the names may come from the application, so it is known only here
    review: list[Item] = field(default_factory=list)
    away: list[dict[str, Any]] = field(default_factory=list)  # "while you were away" entries


@dataclass
class _Mail:
    store: Any
    idx: Index
    meta: MailMeta
    reading: Reading
    cls: Classification
    summary: str
    ai: AiResult | None
    counters: Any
    own: str
    can_create: bool  # False for old mail re-read from the backlog: it asks instead of adding applications
    out: Filed = field(default_factory=Filed)

    @property
    def received(self) -> date:
        return local_date(self.meta.received_at)

    @property
    def verified(self) -> bool:
        return sender_verified(self.meta.from_header, self.meta.auth_results)

    def payload(self, group: str, **extra: Any) -> dict[str, Any]:
        out = {
            "group": group,
            "subject": extra.pop("subject", self.meta.subject)[:200],
            "from": self.meta.from_header[:200],
            "classification": self.cls.classification,
            "confidence": round(self.cls.confidence, 2),
            "summary": self.summary,
            "received_at": self.meta.received_at.isoformat(),
            "action_needed": self.ai.action_needed if self.ai else (self.reading.action_needed or None),
            "thread_id": self.meta.thread_id,
            **extra,
        }
        if self.reading.deadline:
            out["deadline"] = self.reading.deadline.isoformat()
        return out

    def ask(self, type_: str, payload: dict[str, Any], reason: str, app_code: str | None = None) -> None:
        self.out.review.append(Item(type_, app_code, payload, reason))

    def tell(self, app: dict[str, Any] | None, *, status_from=None, status_to=None, classification=None, **extra: Any) -> None:
        """One "while you were away" line."""
        self.out.away.append({
            "app_code": app["app_code"] if app else None,
            "company": app["company"] if app else None,
            "role": app["role"] if app else None,
            "classification": classification or self.cls.classification,
            "summary": self.summary,
            "action_needed": self.ai.action_needed if self.ai else (self.reading.action_needed or None),
            "status_from": status_from,
            "status_to": status_to,
            **extra,
        })


def file_mail(
    store, idx: Index, meta: MailMeta, reading: Reading, cls: Classification, summary: str, *,
    ai: AiResult | None, counters, own: str = "", can_create: bool = True, ask_what: bool = False,
) -> Filed:
    """`ask_what`: nobody could read this mail for sure, and its person is asked what it is (see unsure.py)."""
    m = _Mail(store, idx, meta, reading, cls, summary, ai, counters, own, can_create)
    if reading.bounce:
        _bounced(m)
    elif reading.ignore:
        counters.bump("irrelevant")
    elif reading.complete:
        _from_template(m)
    elif reading.template:
        _from_broken_layout(m)
    else:
        _from_words(m)
    if ask_what:
        _ask_what_it_is(m)
    m.out.summary = m.summary
    for item in m.out.review:  # an item on an application shows its names when the e-mail states none
        if app := idx.apps.get(item.app_code or ""):
            for key in ("company", "role"):
                item.payload[key] = item.payload.get(key) or app.get(key)
    return m.out


def _ask_what_it_is(m: _Mail) -> None:
    """One question in place of what the rules would have asked. Mail in which they found a question to you says enough,
    and mail about several jobs has a question for each already."""
    asked = m.out.review
    if m.cls.confident or len(asked) > 1:
        return
    job = m.reading.jobs[0] if m.reading.jobs else None
    payload = asked[0].payload if asked else m.payload(
        "other" if m.verified else "unconfirmed", company=job.company if job else None, role=job.role if job else None)
    m.out.review = [Item(unsure.TYPE, m.out.app_code, unsure.payload_of(payload), unsure.REASON)]


# ---- shared -----------------------------------------------------------------------------------------------------


def job_key(company: str | None, role: str | None) -> tuple[str, str]:
    return norm_text(company), norm_text(role)


def _fits(job: JobEvent) -> JobEvent:
    """Names no longer than the form takes."""
    return replace(job, **{k: v[:SHORT_TEXT] for k in ("company", "role", "location", "job_ref") if (v := getattr(job, k))})


def distinct_jobs(jobs: list[JobEvent]) -> list[JobEvent]:
    """The same company and role named twice in one e-mail is one application, except at a hidden employer: two
    "Confidential" jobs in one list are two."""
    out: dict[Any, JobEvent] = {}
    for n, job in enumerate(map(_fits, jobs)):
        hidden = job.company and is_placeholder_company(norm_company(job.company))
        out[n if hidden else job_key(job.company, job.role)] = job
    return list(out.values())


def template_summary(jobs: list[JobEvent], text: str) -> str:
    """What a recognised layout says, in one line, before the e-mail is filed. News and tasks about one application are
    then said again by event_summary, which may know more names."""
    if len(jobs) > 1:
        listed = "; ".join(f"{j.company} ({j.role})" if j.role else str(j.company) for j in jobs)
        return f"{len(jobs)} applications: {listed}."[:280]
    job = jobs[0]
    for_role = f" for {job.role}" if job.role else ""
    said = {
        "applied": f"Application sent to {job.company}{for_role}.",
        "acknowledged": f"{job.company} received your application{for_role}.",
        "rejected": f"{job.company} is not moving forward with your application{for_role}.",
        "viewed": f"{job.company} viewed your application{for_role}.",
    }.get(job.event)
    return said or summarize(text) or f"{job.company}: {job.event}{for_role}."


def _cut(text: str, limit: int) -> str:
    """No longer than `limit`, cut at a word."""
    return text if len(text) <= limit else text[: max(limit - 1, 0)].rsplit(" ", 1)[0] + "…"


def event_summary(
    event: str, company: str | None, role: str | None, *, subject: str, text: str, platform: str, deadline: date | None
) -> str:
    """What happened, to which application, in a sentence of ours: the mail's own first sentences are mostly thanks,
    and a rejection that opens with them reads like a receipt. `event`: one of _TOLD."""
    hidden = not company or is_placeholder_company(norm_company(company))
    who = "The employer" if hidden else company
    for_role = f" for {role}" if role else ""
    video = bool(_VIDEO.search(f"{subject}\n{text}"))
    due = f"{deadline.day} {deadline:%b %Y}" if deadline else None
    if event == "rejected":
        said = f"{who} is not moving forward with your application{for_role}."
    elif event in ("interview", "assessment"):
        what = "a video interview" if video else f"an {event}"
        said = f"{who} invites you to {what}{for_role}" + (f", to be completed by {due}." if due else ".")
    elif event == "reminder":
        what = "video interview" if video else "assessment"
        said = f"Reminder: your {what}{for_role} at {'the employer' if hidden else company} is still pending."
        said += f" It is due by {due}." if due else ""
    elif asked := asking_sentence(text):
        quote = " ".join(_GREETING_LINES.sub("", asked.strip()).split())
        quote = re.sub(r"(?<=:) \d{1,2}[.)]$", "", quote)  # the number of a list's first line is not the question
        head = f'{who} sent you a message about your application{for_role}. It asks: "'
        said = f'{head}{_cut(quote, _SUMMARY_MAX - len(head) - 1)}"'
    elif platform in _JOB_BOARDS:  # a board tells you there is a message and keeps the words
        said = f"{who} sent you a message on {platform} about your application{for_role}. Log in to {platform} to read it."
    else:
        said = f"{who} sent you a message about your application{for_role}."
    return _cut(said, _SUMMARY_MAX)


def _say_what_happened(
    m: _Mail, event: str | None, job: JobEvent | None, app: dict[str, Any] | None = None, own: str | None = None
) -> None:
    """Make the summary ours, for news or a task that a template or the rules are sure of. An unsure reading stays,
    and so does the AI's summary, except that a rejection says so first: the AI's own words may not. Names: what the mail states, then the company whose own domain wrote, then the application the
    e-mail is linked to (`app`): never one that is only suggested."""
    if not m.cls.confident or event not in _TOLD or (m.ai and event != "rejected"):
        return
    linked = {k: v for k, v in (app or {}).items() if v and str(v).lower() != _NO_ROLE}
    said = event_summary(
        event, (job.company if job else None) or own or linked.get("company"), (job.role if job else None) or linked.get("role"),
        subject=m.meta.subject, text=m.reading.text, platform=platform_of(m.meta.from_header), deadline=m.reading.deadline)
    if m.ai:  # from the answer itself, not from m.summary: this runs again once the application is known
        theirs = mask_codes((m.ai.summary or "").replace("\x00", ""))
        said = _cut(f"{said} {theirs}".strip(), _SUMMARY_MAX)
    m.summary = said


def _read_event(cls: Classification, job: JobEvent | None) -> str | None:
    """What happened, where no complete template says so. A partial reading's event counts when it agrees with the class:
    only it tells a reminder from an assessment."""
    return job.event if job and EVENT_CLASS[job.event] == cls.classification else CLASS_EVENT.get(cls.classification)


def _write(m: _Mail, app: dict[str, Any], changes: dict[str, Any]) -> bool:
    """Write an application. False when somebody changed it meanwhile: that becomes a question, never an overwrite."""
    if not changes:
        return True
    row = m.store.update_app(app["app_code"], changes, app["updated_at"])
    if row is None:
        m.counters.bump("conflicts")
        m.ask("conflict", m.payload("other", proposed_changes=changes),
              "The application was changed while syncing, so the update was not applied.", app["app_code"])
        return False
    index_app(m.idx, row)
    if "status" in changes:
        m.counters.bump("status_changes")
    m.counters.bump("applications_updated")
    return True


def _answered(m: _Mail, app_code: str) -> bool:
    """Did you already write on this thread after the e-mail? (It can be synced before the mail it answers is read.)"""
    at = m.meta.received_at
    return any(
        r.get("direction") == "out" and r["gmail_thread_id"] == m.meta.thread_id and r.get("received_at")
        and datetime.fromisoformat(r["received_at"]) > at
        for r in m.store.app_emails(app_code, [m.meta.thread_id])
    )


def _reply(
    m: _Mail, app: dict[str, Any], proposed: str | None, payload: dict[str, Any], *, trusted: bool, off_thread_ai: bool
) -> tuple[dict[str, Any], Item | None]:
    """What a reply changes on its application, and what has to be asked instead."""
    code, changes, item = app["app_code"], {}, None
    status_payload = {**payload, "current_status": app["status"], "suggested_status": proposed}
    newer = m.received.isoformat() > str(app.get("last_update_date") or "")[:10]
    # Only the AI can read a specific interview time, and only one the e-mail itself states is kept.
    when = m.ai.interview_at() if m.ai and m.cls.classification == "Interview" else None
    if when is not None and not interview_time_is_plausible(when, m.meta.received_at, f"{m.meta.subject}\n{m.reading.text}"):
        m.counters.bump("interview_times_rejected")
        when = None
    if not trusted:
        if proposed and proposed != app["status"]:
            status_payload["group"] = "unconfirmed"
            item = Item("blocked_status_change", code, status_payload,
                        "The sender could not be verified (Gmail found no passing DMARC, DKIM or SPF result for its domain) "
                        "and the e-mail is not on a tracked thread, so nothing was changed.")
        return changes, item
    actor = m.store.status_actor(code) if needs_status_actor(app["status"], proposed) else "app"
    d = decide_status(app["status"], proposed, locked=bool(app.get("status_locked")), updated_by=actor)
    if d.action == APPLY and off_thread_ai:
        # The AI's reading of an e-mail outside a tracked thread is a suggestion, not a decision.
        if when is not None and not app.get("interview_at"):
            status_payload["suggested_interview_at"] = when.isoformat()
        item = Item("blocked_status_change", code, status_payload,
                    "Suggested by the AI from an e-mail that is not on a tracked thread: confirm before it changes the status.")
    elif d.action == APPLY:
        changes["status"] = proposed
    elif d.action == REVIEW:
        item = Item("blocked_status_change", code, status_payload, d.reason)
    if not app.get("status_locked"):
        if newer:
            changes["last_update_date"] = m.received.isoformat()
        # Same-day mail: keep a richer summary someone already wrote.
        if m.summary and (newer or not app.get("latest_reply_summary")):
            changes["latest_reply_summary"] = m.summary
        # Never overwrite an interview time that is already set.
        if when is not None and not app.get("interview_at") and not off_thread_ai:
            changes["interview_at"] = when.isoformat()
    return changes, item


def _wait_for_you(m: _Mail, app_code: str, item: Item | None) -> Item | None:
    """Something waits for your answer: its own item, or the mark on the question already being asked."""
    if _answered(m, app_code):
        return item
    if item is None:
        return Item("unmatched_email", app_code, m.payload("answer"), "Waits for your answer.")
    item.payload["group"] = "answer"
    return item


def _covered_by_an_earlier_update(m: _Mail, app: dict[str, Any]) -> bool:
    return m.received.isoformat() < str(app.get("last_update_date") or "")[:10]


# ---- drafts waiting in review ----------------------------------------------------------------------------------


def _waiting_drafts(m: _Mail, company: str | None, role: str | None, job_ref: str | None = None) -> list[dict[str, Any]]:
    """Open "new application" questions about this company and role, from other e-mails. Another LinkedIn number is
    another job."""
    out = []
    for item in m.store.open_new_applications():
        draft = (item.get("payload") or {}).get("draft") or {}
        if item_message_id(item) != m.meta.id and compare_company(company, draft.get("company")) == SAME \
                and compare_role(role, draft.get("role")) == SAME and not other_posting(job_ref, draft.get("job_ref")):
            out.append(item)
    return out


def _close_drafts(m: _Mail, items: list[dict[str, Any]], app: dict[str, Any]) -> None:
    """The application they asked about exists now: link their e-mails and close them. The e-mail first, the item
    last, so that a run cut short finds the item still open and does it again."""
    for item in items:
        mid = item_message_id(item)
        if mid:
            fields: dict[str, Any] = {}
            if not (item.get("payload") or {}).get("source_message_id"):  # an e-mail naming several jobs is never linked
                fields["app_code"] = app["app_code"]
            if not any(o["id"] != item["id"] and o["status"] == "open" for o in m.store.items_about(mid)):
                fields["needs_review"] = False
            if fields:
                m.store.update_email(mid, fields)
        m.store.close_review_item(item["id"], "approved")


def _close_answered_drafts(m: _Mail, app: dict[str, Any]) -> None:
    """A draft that is this application's own mail (same job, same days) no longer asks whether to add it. A
    confirmation has nothing left to ask. A rejection is applied to the application first, and mail that waits for your
    answer goes on waiting, now on the application: neither may be lost with the draft. A draft that asks "is it
    APP-x?" is a question for you, and later mail never answers it."""
    code, stale = app["app_code"], []
    for item in _waiting_drafts(m, app.get("company"), app.get("role")):
        app = m.idx.apps[code]  # an earlier draft may have given it its LinkedIn number
        payload = item["payload"]
        draft = payload["draft"]
        applied = draft.get("date_applied")
        if payload.get("similar_app_code") or not (applied and confirms(app, draft.get("platform"), date.fromisoformat(applied))):
            continue
        if other_number(requisitions(draft.get("job_ref"), draft.get("role")), app) \
                or other_posting(draft.get("job_ref"), app.get("job_ref")):
            continue  # another opening with the same name
        verified = payload.get("group") != "unconfirmed"
        if payload.get("event") == "rejected":
            if verified and _take_rejection(m, app["app_code"], payload):
                stale.append(item)
        elif verified and (payload.get("group") == "answer" or payload.get("event") in ACTION_EVENTS):
            _still_waits(m, item, m.idx.apps[app["app_code"]])
        else:
            stale.append(item)
            if verified and payload.get("event") == "applied":
                _write(m, app, posting_to_fill(app, draft.get("job_ref")))
    _close_drafts(m, stale, m.idx.apps[code])


def _take_rejection(m: _Mail, code: str, payload: dict[str, Any]) -> bool:
    """A rejection that arrived before its application was added. False: it stays a question."""
    app = m.idx.apps[code]
    if app["status"] == "Rejected":
        return True
    actor = m.store.status_actor(code) if needs_status_actor(app["status"], "Rejected") else "app"
    if decide_status(app["status"], "Rejected", locked=bool(app.get("status_locked")), updated_by=actor).action != APPLY:
        return False
    day = local_date(datetime.fromisoformat(payload["received_at"])).isoformat()
    changes = {"status": "Rejected", "last_update_date": max(day, str(app.get("last_update_date") or "")[:10])}
    if payload.get("summary"):
        changes["latest_reply_summary"] = payload["summary"]
    return _write(m, app, changes)


def _still_waits(m: _Mail, item: dict[str, Any], app: dict[str, Any]) -> None:
    """The draft's e-mail needs an answer: it becomes the application's "waits for you" item. The e-mail first, the item
    last, as for a closed draft."""
    payload = {k: v for k, v in item["payload"].items() if k != "draft"}
    payload.update(group="answer", company=app["company"], role=app["role"])
    mid = item_message_id(item)
    if mid and not payload.get("source_message_id"):
        m.store.update_email(mid, {"app_code": app["app_code"]})
    m.store.update_review_item(item["id"], {"type": "unmatched_email", "app_code": app["app_code"], "payload": payload,
                                            "reason": "Waits for your answer."})


# ---- a complete template ---------------------------------------------------------------------------------------


def _from_template(m: _Mail) -> None:
    jobs = distinct_jobs(m.reading.jobs)
    platform = platform_of(m.meta.from_header)
    m.summary = template_summary(jobs, m.reading.text)
    if len(jobs) == 1:  # a list of several stays a list
        _say_what_happened(m, jobs[0].event, jobs[0])
    matched = False
    taken: set[str] = set()  # applications this e-mail's earlier jobs are about
    asked: set[str] = set()  # and those its earlier questions point at: two listed jobs point at two when two fit
    for job in jobs:
        single = len(jobs) == 1
        match = _match_job_event(m, job, platform, single)
        if match.app_code in taken and is_placeholder_company(norm_company(job.company)):
            match = JobMatch("unclear", candidates=[match.app_code])  # two listed jobs of hidden employers are two
        before = set(m.idx.apps)
        matched |= match.outcome == "attach"
        if len(jobs) > 1:
            m.summary = template_summary([job], m.reading.text)
        if match.outcome == "attach":
            _attach(m, job, m.idx.apps[match.app_code], platform, single)
        elif job.event == "viewed":
            continue  # nothing to add or decide
        elif match.outcome == "new":
            _not_tracked(m, job, platform, single)
        else:
            asked.add(_which_one(m, job, platform, match, taken | asked))
        taken |= set(m.idx.apps) - before | ({match.app_code} if match.outcome == "attach" else set())
    if len(jobs) > 1:
        m.summary = template_summary(jobs, m.reading.text)
    m.counters.bump("matched" if matched else "irrelevant" if m.cls.classification == "Irrelevant" else "unmatched")


def _stated_refs(m: _Mail, job: JobEvent | None, single: bool = True) -> frozenset[str]:
    """The requisition numbers the e-mail states for this job. A subject speaks for one job only."""
    subject = m.meta.subject if single else None
    return requisitions(job.job_ref, job.role, subject) if job else requisitions(subject=subject)


def closes_a_later_attempt(job: JobEvent, app: dict[str, Any], drafts: list[dict[str, Any]]) -> bool:
    """A rejection that says you applied on a day `app` was not applied on, while another attempt of about that day
    waits in review: it is that attempt's, and never closes the earlier one."""
    day = job.applied_on
    if job.event != "rejected" or not day or confirms(app, app.get("platform"), day):
        return False
    return any(d.get("date_applied") and abs((date.fromisoformat(d["date_applied"]) - day).days) <= CONFIRM_DAYS
               for d in drafts)


def another_attempt(app: dict[str, Any], day: date | None, questions: list[dict[str, Any]], job_ref: str | None = None) -> bool:
    """While "did you apply to this again?" is open about `app`, news is about the attempt on the list only when the day
    it states is that attempt's. Anything else may be the other one's: it changes nothing and is asked."""
    others = [date.fromisoformat(q["draft"]["date_applied"]) for q in questions
              if q.get("again") and q.get("similar_app_code") == app["app_code"]
              and not other_posting(job_ref, q["draft"].get("job_ref"))]
    if not others:
        return False
    if day is None or not confirms(app, app.get("platform"), day):
        return True
    ours = date.fromisoformat(str(app["date_applied"])[:10])
    return any(abs((day - other).days) <= abs((day - ours).days) for other in others)


def _questions(m: _Mail) -> list[dict[str, Any]]:
    return [i.get("payload") or {} for i in m.store.open_new_applications()]


_UNANSWERED = "you have not said yet whether you applied to this again"


def _match_job_event(m: _Mail, job: JobEvent, platform: str, single: bool) -> JobMatch:
    """A confirmation that states no day was sent on the day it arrived."""
    found = match_job(m.idx, job.company, job.role, platform, event=job.event, applied_on=job.applied_on or m.received,
                      refs=_stated_refs(m, job, single), thread=m.meta.thread_id if single else None,
                      board=platform in _JOB_BOARDS, posted=postings(job.job_ref))
    if found.outcome == "attach" and job.event == "rejected":
        drafts = [i["payload"]["draft"] for i in _waiting_drafts(m, job.company, job.role, job.job_ref)]
        if closes_a_later_attempt(job, m.idx.apps[found.app_code], drafts):
            return JobMatch("unclear", candidates=[found.app_code])
    if found.outcome == "attach":
        day = job.applied_on or (m.received if job.event in CONFIRMING_EVENTS else None)
        if another_attempt(m.idx.apps[found.app_code], day, _questions(m), job.job_ref):
            return JobMatch("duplicate", found.app_code, [found.app_code], _UNANSWERED)
    return found


def _draft(m: _Mail, job: JobEvent, platform: str, **extra: Any) -> dict[str, Any]:
    return {
        "company": job.company,
        "role": job.role,
        "location": job.location,
        "platform": platform,
        "job_ref": job.job_ref,
        "date_applied": (job.applied_on or m.received).isoformat(),
        **extra,
    }


def _about(job: JobEvent) -> dict[str, Any]:
    number = {"job_ref": job.job_ref} if job.job_ref else {}
    return {"event": job.event, "company": job.company, "role": job.role, **number}


def _attach(m: _Mail, job: JobEvent, app: dict[str, Any], platform: str, single: bool) -> None:
    if job.event == "viewed":
        return  # stored, changes nothing
    code = app["app_code"]
    proposed = STATUS_FOR_CLASS[EVENT_CLASS[job.event]]
    if not (m.verified or m.meta.thread_id in (app.get("gmail_thread_ids") or [])):
        m.counters.bump("unverified_senders")
        payload = m.payload("unconfirmed", **_about(job), current_status=app["status"], suggested_status=proposed)
        reason = ("The sender could not be verified (Gmail found no passing DMARC, DKIM or SPF result for its domain), "
                  "so nothing was changed.")
        if proposed and proposed != app["status"]:
            m.ask("blocked_status_change", payload, reason, code)
        else:
            m.ask("unmatched_email", {**payload, "suggested_app_code": code}, reason)
        return

    changes: dict[str, Any] = {}
    if single:
        m.out.app_code = code
        _say_what_happened(m, job.event, job, app)
        threads = app.get("gmail_thread_ids") or []
        if not app.get("status_locked") and m.meta.thread_id not in threads:
            changes["gmail_thread_ids"] = [*threads, m.meta.thread_id]  # so that replies are recognised
    if job.event == "applied":
        changes.update(posting_to_fill(app, job.job_ref))
    item = None
    is_reply = EVENT_CLASS[job.event] in HUMAN_REPLY_CLASSES
    older = is_reply and _covered_by_an_earlier_update(m, app)
    if is_reply and not older:
        more, item = _reply(m, app, proposed, m.payload("other", **_about(job)), trusted=True, off_thread_ai=False)
        changes.update(more)
    written = _write(m, app, changes)
    if written and job.event in (*CONFIRMING_EVENTS, "rejected"):
        _close_answered_drafts(m, m.idx.apps[code])  # also what a run cut short left open
    if is_reply and not older:
        if written and job.event != "rejected":
            item = _wait_for_you(m, code, item)
            if item is not None:
                item.payload.update(_about(job))
        status_to = changes.get("status") if written else None
        m.tell(app, classification=EVENT_CLASS[job.event], status_from=app["status"] if status_to else None, status_to=status_to)
    if written and item is not None:
        m.out.review.append(item)


def _create(m: _Mail, data: dict[str, Any], *, link: bool, threads: list[str]) -> dict[str, Any]:
    values = {k: v for k, v in data.items() if v is not None}
    values.setdefault("status", "Waiting for Reply")
    values.setdefault("last_update_date", values["date_applied"])
    values["gmail_thread_ids"] = threads
    row = m.store.insert_app(values)
    index_app(m.idx, row)
    m.counters.bump("created")
    if link:
        m.out.app_code = row["app_code"]
    return row


def _known_as(m: _Mail, job: JobEvent) -> str | None:
    """The application with this title that one of its own e-mails already named by this company: an employer under
    another name, attached there by you or by its number and thread."""
    if not job.role or is_placeholder_company(norm_company(job.company)):
        return None
    name = f" {norm_text(job.company)} "
    for app in m.idx.apps.values():
        if compare_role(job.role, app.get("role")) != SAME or other_posting(job.job_ref, app.get("job_ref")):
            continue
        for row in m.store.app_emails(app["app_code"], app.get("gmail_thread_ids") or []):
            if name in f" {norm_text(row.get('subject'))} {norm_text(row.get('summary'))} ":
                return app["app_code"]
    return None


def _not_tracked(m: _Mail, job: JobEvent, platform: str, single: bool) -> None:
    """Nothing tracked is this job. While an "is it APP-x?" question about it is open, it is asked too, never added."""
    threads = [m.meta.thread_id] if single else []
    verified = m.verified
    similar = folding.open_question(m.store, m.idx, {
        **_about(job), "from": m.meta.from_header,
        "thread_id": m.meta.thread_id if single else None, "subject": m.meta.subject if single else None,
    })
    why = f"It may be {similar}: you have not answered that question about this job yet." if similar else ""
    if not similar and job.event in CONFIRMING_EVENTS and (similar := _known_as(m, job)):
        why = f"It may be {similar}: an e-mail of that application already used this company name."
    extra = {"similar_app_code": similar} if similar else {}
    if job.event in CONFIRMING_EVENTS:
        if verified and m.can_create and job.company and job.role and not similar:
            app = _create(m, _draft(m, job, platform), link=single, threads=threads)
            _close_answered_drafts(m, app)
            m.tell(app, classification="Application Confirmation", new_application=True)
        else:
            group = "unconfirmed" if not verified else "duplicate" if similar else "other"
            m.ask("new_application", m.payload(group, **_about(job), draft=_draft(m, job, platform), **extra),
                  why or "Application confirmation for a job that is not on your list.")
        return

    if job.event == "rejected":
        waiting = [i for i in _waiting_drafts(m, job.company, job.role, job.job_ref)
                   if not i["payload"].get("similar_app_code")]
        refs = [i["payload"]["draft"].get("job_ref") for i in waiting]
        two = any(other_posting(a, b) for a in refs for b in refs)  # two openings wait, and it says not which
        if verified and m.can_create and waiting and not similar and not two:
            # Rejected before you added it: one application, already rejected.
            first = min((i["payload"]["draft"] for i in waiting), key=lambda d: d.get("date_applied") or "")
            threads += [i["payload"]["thread_id"] for i in waiting
                        if i["payload"].get("thread_id") and not i["payload"].get("source_message_id")]
            data = _draft(m, job, platform)
            data.update({k: v for k, v in first.items() if k in data and v})
            # The draft has waited: it is matched again, number included, against what is on the list now.
            found = match_job(m.idx, data["company"], data["role"], data["platform"], event="rejected",
                              applied_on=date.fromisoformat(data["date_applied"]),
                              refs=requisitions(data.get("job_ref"), data["role"]), posted=postings(data.get("job_ref")))
            if found.outcome == "new":
                if single:
                    _say_what_happened(m, job.event, job, data)
                data.update(status="Rejected", last_update_date=m.received.isoformat(), latest_reply_summary=m.summary)
                app = _create(m, data, link=single, threads=list(dict.fromkeys(threads)))
                _close_drafts(m, waiting, app)
                m.tell(app, classification="Rejection", status_to="Rejected", new_application=True)
                return
            similar = found.app_code or next(iter(found.candidates), None)
            extra = {"similar_app_code": similar, "candidates": found.candidates} if similar else {}
            why = f"It may be {similar}, which was added since the question about this job was asked." if similar else ""

    status = STATUS_FOR_CLASS[EVENT_CLASS[job.event]]
    calm = "duplicate" if similar else "other"
    group = "unconfirmed" if not verified else calm if job.event == "rejected" else "answer"
    m.ask("new_application", m.payload(group, **_about(job), draft=_draft(m, job, platform, status=status), **extra),
          why or "About a job that is not on your list.")
    m.tell(None, classification=EVENT_CLASS[job.event])


def _which_one(m: _Mail, job: JobEvent, platform: str, match: JobMatch, spoken_for: set[str]) -> str | None:
    """It may be an application already tracked: never merged, never added, only asked. Returns the one the question
    points at: one that no other job of this e-mail is about, when one fits."""
    proposed = STATUS_FOR_CLASS[EVENT_CLASS[job.event]]
    confirmation = job.event == "applied" or (job.event == "acknowledged" and bool(job.role))
    if match.outcome == "duplicate" or confirmation or not match.candidates:
        fits = [c for c in (match.app_code, *match.candidates) if c]
        similar = next((c for c in fits if c not in spoken_for), next(iter(fits), None))
        group = "other" if not similar else "answer" if job.event in ACTION_EVENTS else "duplicate"
        extra = {"draft": _draft(m, job, platform, **({"status": proposed} if proposed else {})),
                 "similar_app_code": similar, "candidates": match.candidates}
        if match.outcome == "duplicate" and not match.why:
            extra["again"] = True  # until you answer, news without a date changes no attempt (see another_attempt)
        reason = (f"It may be {similar}: {match.why}." if match.why else
                  f"You may have applied to this again: it looks like {similar}." if match.outcome == "duplicate" else
                  "It may be an application you already have." if similar else "It could not be matched to an application.")
        type_ = "new_application"
    else:
        group = "answer" if m.reading.action_needed else "other"
        extra = {"candidates": match.candidates, "suggested_status": proposed}
        reason = "Fits more than one application, so nothing was changed."
        type_ = "unmatched_email"
    m.ask(type_, m.payload(group if m.verified else "unconfirmed", **_about(job), **extra), reason)
    return extra.get("similar_app_code")


# ---- a known sender, an unexpected layout ----------------------------------------------------------------------


def _from_broken_layout(m: _Mail) -> None:
    """Never writes to an application: what was read is offered for you to decide."""
    if m.cls.classification == "Irrelevant":
        m.counters.bump("irrelevant")
        return
    jobs: list[JobEvent | None] = list(distinct_jobs(m.reading.jobs)) or [None]
    platform = platform_of(m.meta.from_header)
    on_thread = m.idx.by_thread.get(m.meta.thread_id, [])
    linked = m.idx.apps[on_thread[0]] if len(on_thread) == 1 and len(jobs) == 1 else None
    if linked:
        m.out.app_code = linked["app_code"]
    if len(jobs) == 1:
        _say_what_happened(m, _read_event(m.cls, jobs[0]), jobs[0], linked)
    m.counters.bump("matched" if linked else "unmatched")
    waits = m.reading.action_needed or m.cls.classification in ("Interview", "Assessment")
    group = "unconfirmed" if not m.verified else "answer" if waits else "other"
    why = "The layout of this e-mail was not the expected one, so nothing was changed. "

    for job in jobs:
        confirming = m.cls.classification in _CONFIRMING or bool(job and job.event in CONFIRMING_EVENTS)
        proposed = None if confirming else m.cls.status
        about = _about(job) if job else {"event": None, "company": None, "role": None}
        if linked:
            if proposed and m.cls.confident and proposed != linked["status"]:
                m.ask("blocked_status_change",
                      m.payload(group, **about, current_status=linked["status"], suggested_status=proposed),
                      why + "Check what it says.", linked["app_code"])
            elif waits and not _answered(m, linked["app_code"]):
                m.ask("unmatched_email", m.payload("answer", **about), "Waits for your answer.", linked["app_code"])
            continue
        if confirming and _offer_as_new(m, job, platform, group, about, why):
            continue
        match = match_job(m.idx, job.company, job.role, platform, event=job.event, applied_on=job.applied_on or m.received,
                          refs=_stated_refs(m, job, len(jobs) == 1)) if job and job.company else None
        if confirming or m.cls.is_human_reply or job or platform not in _JOB_BOARDS:
            found = match or match_email(m.idx, m.meta.thread_id, m.meta.from_header, m.meta.subject, m.reading.text)
            m.ask("unmatched_email",
                  m.payload(group, **about, suggested_app_code=found.app_code, candidates=found.candidates,
                            suggested_status=proposed),
                  why + "Attach it to the application it is about.")


def _offer_as_new(m: _Mail, job: JobEvent | None, platform: str, group: str, about: dict, why: str) -> bool:
    """A confirmation in an unexpected layout that is probably not one already tracked: nothing tracked matches, the
    role it mentions is another one, or it comes too long after that application."""
    draft = _draft(m, job, platform) if job else _draft_from_words(m, None)
    draft["company"] = draft["company"] or _draft_from_words(m, job)["company"]
    if not draft["company"]:
        return False
    event = job.event if job else CLASS_EVENT.get(m.cls.classification)
    applied = (job.applied_on if job else None) or m.received
    match = match_job(m.idx, draft["company"], draft["role"], platform, event=event, applied_on=applied,
                      refs=_stated_refs(m, job))
    other_role = late = False
    if match.outcome == "attach":
        app = m.idx.apps[match.app_code]
        other_role = not draft["role"] and not role_matches(app.get("role"), f"{m.meta.subject} {m.reading.text[:800]}")
        late = event == "applied" and not confirms(app, platform, applied)
        if not (other_role or late):
            return False
    m.ask("new_application",
          m.payload(group if other_role or match.outcome == "new" else "duplicate", **about, draft=draft,
                    similar_app_code=match.app_code, candidates=match.candidates,
                    **({"again": True} if late and not other_role else {})),
          why + "Check the details before adding it.")
    return True


# ---- words: rules or AI ----------------------------------------------------------------------------------------


def resolve_link(
    idx: Index, cls: Classification, match: Match, meta: MailMeta, body: str, human_sender: bool = True, role: str | None = None
):
    """Which application, if any, may this email be linked to? Returns (application, role_conflict).

    - Irrelevant mail, ambiguous and weak matches: never linked.
    - A tracked thread is authoritative: it links anything that is not Irrelevant, and adds nothing to the application.
    - Any other match (contact / company) must come from a confident Confirmation, Auto-ack or human reply, and for
      Confirmation / Auto-ack the ROLE must match too: the stated one (`role`) when there is one, else the role's words
      near the top. A same-company, different-role mail comes back as `role_conflict` (the application that matched on
      company only) so it can be offered as a new application."""
    if cls.classification == "Irrelevant" or match.app_code is None or match.weak:
        return None, None
    app = idx.apps[match.app_code]
    if match.method == "thread":
        return app, None
    if not (cls.confident and cls.classification in LINKABLE):
        return None, None
    if cls.classification == "Recruiter Reply" and not human_sender:
        return None, None  # an automated mail the AI called a reply: not evidence about any application
    if cls.classification in _CONFIRMING:
        same = compare_role(role, app.get("role")) == SAME if role else role_matches(app.get("role"), f"{meta.subject} {body[:800]}")
        if not same:
            return None, app
    return app, None


def _draft_from_words(m: _Mail, job: JobEvent | None, own: str | None = None) -> dict[str, Any]:
    """Best-effort fields for a job that matches nothing: only what its wording states. `own`: the company whose own
    domain wrote, which also earns the draft the requisition number the title or the subject states."""
    company = (job.company if job else None) or own
    if company is None:
        found = re.search(r"(?:submitted|sent) to\s+(.{2,60}?)\s*(?:[.!\n]|$)", m.reading.text, re.I)
        company = stated_name(found.group(1)) if found else None
    role = job.role if job else None
    refs = requisitions(role=role, subject=m.meta.subject) if own else None
    return {
        "company": company,
        "role": role,
        "platform": platform_of(m.meta.from_header),
        "date_applied": m.received.isoformat(),
        "subject": m.meta.subject[:200],
        **({"job_ref": min(refs).upper()} if refs else {}),
    }


def _propose(m: _Mail, job: JobEvent | None, own: str, refs: frozenset[str]) -> None:
    """The employer's own domain wrote about a job that is not on the list: offered as an application, never added,
    since words are no complete template. News after a receipt that still waits for the same job takes that receipt's
    day, so that adding both from the list adds one application (review._already_listed)."""
    event, status = CLASS_EVENT[m.cls.classification], STATUS_FOR_CLASS[m.cls.classification]
    draft = _draft_from_words(m, job, own)
    if status:
        draft["status"] = status
    company, role = draft["company"], draft["role"]
    if event not in CONFIRMING_EVENTS:
        waiting = [i["payload"]["draft"] for i in _waiting_drafts(m, company, role)
                   if i["payload"].get("group") != "unconfirmed" and not i["payload"].get("similar_app_code")]
        days = [d["date_applied"] for d in waiting if d.get("date_applied") and not other_number(refs, d)]
        draft["date_applied"] = min(days, default=draft["date_applied"])
    about = {"event": event, "company": company, "role": role}
    similar = folding.open_question(m.store, m.idx, {**about, "from": m.meta.from_header, "subject": m.meta.subject,
                                                     "thread_id": m.meta.thread_id})
    if not similar:  # a title or a name that may be one on the list
        found = match_job(m.idx, company, role, draft["platform"], event=event, refs=refs,
                          applied_on=date.fromisoformat(draft["date_applied"]))
        similar = found.app_code or next(iter(found.candidates), None)
    calm = "duplicate" if similar else "other"
    group = calm if event in (*CONFIRMING_EVENTS, "rejected") else "answer"
    m.ask("new_application",
          m.payload(group, **about, draft=draft, **({"similar_app_code": similar} if similar else {})),
          f"It may be {similar}." if similar else "About a job that is not on your list.")


def _from_words(m: _Mail) -> None:
    cls, meta, idx, body = m.cls, m.meta, m.idx, m.reading.text
    job = m.reading.jobs[0] if m.reading.jobs else None
    on_thread = meta.thread_id in idx.by_thread
    # A "Recruiter Reply" counts when a person sent it (or a job board relayed one), or when a mailbox somebody reads
    # asks you something on a tracked thread. An automated mail read as a reply changes nothing.
    person = sender_is_human(meta.from_header, meta.subject) or (m.reading.asks and on_thread)
    automated_reply = cls.classification == "Recruiter Reply" and not person
    human_reply = cls.is_human_reply and not automated_reply
    if automated_reply:
        m.counters.bump("automated_replies_ignored")
    # Irrelevant mail (alerts, marketing, notifications) is never matched, linked or used to touch an application.
    match = (Match(None, "none") if cls.classification == "Irrelevant"
             else match_email(idx, meta.thread_id, meta.from_header, meta.subject, body))
    # The employer's own domain, verified, for the company the mail names. A thread or a tracked contact needs no such
    # proof, and keeps what it may do.
    own = None
    if not on_thread and match.method not in ("contact_email", "contact_domain") and m.verified:
        own = own_domain_company(meta.from_header, job.company if job else None, meta.subject, body)
    # "unknown": nothing tracked points to this sender, so its words may suggest and nothing more. A domain that only
    # resembles a tracked company's points to nothing.
    route = prefilter(idx, meta.thread_id, meta.from_header, meta.subject, meta.snippet)
    unknown = not own and (route in (None, "unknown") or match.method == "company_lookalike")
    app, role_conflict = resolve_link(idx, cls, match, meta, body, person, job.role if job else None)
    if unknown and match.method not in _STRONG_LINKS:
        app = None
    if own:  # it speaks for its own company only, whatever else the mail names
        app, role_conflict = (a if a and compare_company(own, a.get("company")) == SAME else None
                              for a in (app, role_conflict))
        theirs = [a for a in idx.apps.values() if compare_company(own, a.get("company")) == SAME]
        if job and job.role and cls.classification in _NEWS and theirs \
                and all(compare_role(job.role, a.get("role")) == DIFFERENT for a in theirs):
            app, match = None, Match(None, "none")  # about a job there that is not on the list
    # Two employers that are not one another never get each other's status, whatever domain or address led there. Only a
    # thread says more than the name the mail states.
    if app and match.method != "thread" and job and job.company \
            and compare_company(job.company, app.get("company")) == DIFFERENT:
        app = None
    # Another requisition number is another job: nothing is linked or suggested on the strength of the company alone.
    refs = _stated_refs(m, job)
    held = [a["app_code"] for a in idx.apps.values() if refs & app_requisitions(a)]
    numbered = next(iter(held), None)
    if any(a and other_number(refs, a) for a in (app, role_conflict, idx.apps.get(match.app_code or ""))):
        app, role_conflict, match = None, None, Match(numbered, "company_body" if numbered else "none")
    elif app is None and numbered and cls.classification != "Irrelevant":
        role_conflict, match = None, Match(numbered, "company_body")  # suggested, never acted on
    waits = human_reply and (cls.classification in ("Interview", "Assessment") or m.reading.action_needed
                             or bool(m.ai and m.ai.action_needed))
    company = (job.company if job else None) or own
    about = {"company": company, "role": job.role if job else None, "event": job.event if job else None}
    event = _read_event(cls, job)
    _say_what_happened(m, event, job, own=own)

    # The company and title are one application's and the number another's: asked, naming the former first.
    ours = app["app_code"] if app else next(
        (a["app_code"] for a in named_alike(idx, company, job.role) if not other_number(refs, a)), None) if job else None
    if held and ours and ours not in held and cls.classification != "Irrelevant":
        m.counters.bump("unmatched")
        if cls.confident and human_reply:
            m.tell(None)
        group = "unconfirmed" if unknown or not m.verified else "answer" if waits else "other"
        m.ask("unmatched_email",
              m.payload(group, **about, suggested_app_code=ours, candidates=[ours, *held],
                        suggested_status=None if cls.classification in _CONFIRMING else cls.status),
              f"It may be {ours}, though its requisition number is on {held[0]}.")
        return

    confirming = cls.classification in _CONFIRMING
    if app is not None and cls.confident and (human_reply or confirming) \
            and another_attempt(app, m.received if confirming else None, _questions(m)):
        m.counters.bump("unmatched")
        if human_reply:
            m.tell(None)
        group = "unconfirmed" if not (m.verified or match.method == "thread") else "answer" if waits else "other"
        m.ask("unmatched_email",
              m.payload(group, **about, suggested_app_code=app["app_code"], candidates=match.candidates,
                        suggested_status=None if confirming else cls.status),
              f"It may be {app['app_code']}: {_UNANSWERED}.")
        return

    if app is not None:
        m.counters.bump("matched")
        m.out.app_code = app["app_code"]
        _say_what_happened(m, event, job, app, own)
        # A tracked thread is trusted (only its real participants can reply there). Any other match needs a sender that
        # Gmail verified, or anyone could write "From: hr@<company>" and move the application (see trust.py).
        trusted = match.method == "thread" or m.verified
        if not trusted:
            m.counters.bump("unverified_senders")
        changes: dict[str, Any] = {}
        item = None
        threads = app.get("gmail_thread_ids") or []
        if not app.get("status_locked") and trusted and match.method != "thread" and meta.thread_id not in threads:
            changes["gmail_thread_ids"] = [*threads, meta.thread_id]  # only for mail that earned the link
        older = _covered_by_an_earlier_update(m, app)
        if cls.confident and human_reply and not older:
            more, item = _reply(m, app, cls.status, m.payload("other", **about), trusted=trusted,
                                off_thread_ai=bool(m.ai) and match.method != "thread")
            changes.update(more)
        written = _write(m, app, changes)
        if cls.confident and human_reply and not older:
            if written and waits and trusted:
                item = _wait_for_you(m, app["app_code"], item)
            status_to = changes.get("status") if written else None
            m.tell(app, status_from=app["status"] if status_to else None, status_to=status_to)
        if written and item is not None:
            m.out.review.append(item)
        return

    m.counters.bump("irrelevant" if cls.classification == "Irrelevant" else "unmatched")
    if cls.confident and human_reply:
        m.tell(None)
    if cls.classification == "Irrelevant":
        return
    group = "unconfirmed" if unknown or not m.verified else "answer" if waits else "other"
    from_platform = is_platform_sender(domain_of(split_from(meta.from_header)[1]))
    # Shared mailers send mostly notifications: an unsure one is not worth your attention until the AI has looked.
    noise = (from_platform and not cls.confident) or (automated_reply and not m.reading.asks)
    if role_conflict is not None:
        # Same company, different role: most likely a NEW application, so offer it as a draft.
        draft = _draft_from_words(m, job, own)
        draft["company"] = draft["company"] or role_conflict["company"]
        m.ask("new_application", m.payload(group, **about, draft=draft, similar_app_code=role_conflict["app_code"]),
              f"Confirmation for {role_conflict['company']}, but the role differs from "
              f"{role_conflict['app_code']} ({role_conflict['role']}): probably a new application.")
        return
    if noise and not (unknown and not automated_reply):
        return
    if own and cls.confident and cls.classification in _PROPOSABLE and not (match.app_code or match.ambiguous):
        _propose(m, job, own, refs)
        return
    tracked = idx.apps.get(match.app_code or "")
    names_another = bool(job and job.company) and (tracked is None or compare_company(job.company, tracked["company"]) != SAME)
    if (cls.classification == "Application Confirmation" and match.method == "none") or (confirming and names_another):
        m.ask("new_application", m.payload(group, **about, draft=_draft_from_words(m, job), candidates=match.candidates),
              "Application confirmation with no matching application.")
        return
    payload = m.payload(group, **about, candidates=match.candidates)
    if match.app_code:  # weak (body-only / approximate) match, or an unknown sender: suggest, don't act
        payload["suggested_app_code"] = match.app_code
        reason = ("The sender is new: confirm before it is attached." if unknown else
                  "It names another company than this application's: confirm before it is attached."
                  if job and job.company and compare_company(job.company, tracked["company"]) == DIFFERENT else
                  "Only a weak company-name match (body text or approximate spelling); confirm before it is attached.")
    elif match.ambiguous:
        reason = "Fits several applications equally well."
    else:
        reason = "Could not match this email to an application."
    m.ask("unmatched_email", payload, reason)


# ---- the mail system reporting on your mail --------------------------------------------------------------------


def _bounced(m: _Mail) -> None:
    """Link a delivery failure so that the application shows "Not delivered": by its thread, else by the exact address
    it names when one application has that contact. Never a reply, never a write, nothing to decide."""
    m.counters.bump("bounces")
    codes = set(m.idx.by_thread.get(m.meta.thread_id, [])) or set(m.store.thread_apps(m.meta.thread_id))
    if len(codes) != 1:
        named = {a.lower() for a in _ADDRESS.findall(f"{m.meta.subject}\n{m.reading.text}")}
        codes = {c for a in named if a != m.own and not is_delivery_notice(a) for c in m.idx.by_contact_email.get(a, [])}
    if len(codes) == 1:
        m.out.app_code = codes.pop()
