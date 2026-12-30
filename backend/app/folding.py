"""One open review item per job.

An invitation, its reminders and the acknowledgement that asks something are one thing to deal with. So an incoming
e-mail that needs you, about a job that already has an open item, goes into that item instead of making another one:
the item shows the newest e-mail (date, subject, deadline, link), keeps the fullest names, and lists the others in
payload.related. A possible-duplicate question and an e-mail that needs you about the same job are one item too.

A rejection is the exception: it stays an item of its own, so that answering another question never hides it.

Nothing here writes to an application, and nothing but the one item is written: either it now names the e-mail, or it
does not and a run cut short does that e-mail again.
"""
from dataclasses import dataclass
from typing import Any

from .emails_repo import item_message_id, item_message_ids
from .intake import ACTION_EVENTS, CLASS_EVENT
from .mailers import is_shared_mailer
from .matcher import (
    DIFFERENT, SAME, Index, app_requisitions, compare_company, compare_role, domain_of, is_placeholder_company, norm_company,
    postings, requisitions, split_from,
)

# What a question is about. It stays with the item that asks it, and leaves with it.
_DECISION = ("draft", "similar_app_code", "suggested_app_code", "suggested_status", "current_status", "candidates",
             "suggested_interview_at", "again")


@dataclass
class _Job:
    app: str | None
    company: str | None
    role: str | None
    refs: frozenset[str]
    threads: set[str]
    sender: str
    posted: frozenset[str] = frozenset()  # LinkedIn's number for the job

    @property
    def hidden(self) -> bool:
        """"Confidential" and the like: a name that names nobody."""
        return bool(self.company) and is_placeholder_company(norm_company(self.company))


def _needs_you(payload: dict[str, Any]) -> bool:
    return payload.get("group") == "answer" or payload.get("event") in ACTION_EVENTS


def _rejection(payload: dict[str, Any]) -> bool:
    return (payload.get("event") == "rejected" or payload.get("classification") == "Rejection"
            or payload.get("suggested_status") == "Rejected")


def _foldable(type_: str, payload: dict[str, Any]) -> bool:
    """Incoming mail about one job that either needs you or asks whether the job is one you have. An e-mail naming
    several jobs keeps one item for each, and so does a rejection."""
    if type_ in ("conflict", "unsure_email") or payload.get("direction") == "out" or payload.get("source_message_id") or _rejection(payload):
        return False
    return _needs_you(payload) or payload.get("group") == "duplicate"


def _kind(payload: dict[str, Any]) -> str | None:
    """What it is you are asked to do, for a deadline: a reminder is about the assessment it reminds of."""
    event = payload.get("event") or CLASS_EVENT.get(payload.get("classification"))
    return "assessment" if event == "reminder" else event if event in ACTION_EVENTS else None


def _job(idx: Index, app_code: str | None, payload: dict[str, Any]) -> _Job:
    said = payload.get("draft") or payload
    app = idx.apps.get(app_code or "") or {}
    company, role = said.get("company") or app.get("company"), said.get("role") or app.get("role")
    refs = requisitions(said.get("job_ref"), role, payload.get("subject"))
    threads = {payload.get("thread_id"), *(r.get("thread_id") for r in payload.get("related") or [])} - {None}
    return _Job(app_code, company, role, refs | (app_requisitions(app) if app else frozenset()), threads,
                split_from(payload.get("from"))[1], postings(said.get("job_ref")) or postings(app.get("job_ref")))


def _same_job(a: _Job, b: _Job) -> bool:
    """One requisition number, or one application, or one title at one employer, or one thread. A hidden employer, and
    an address that writes for many employers, join nothing by name: only the number or the thread does. Two named
    employers that are not one another are two jobs, whatever number or application their mails share, and so is one
    title at one employer under two LinkedIn numbers."""
    hidden = a.hidden or b.hidden
    both_named = bool(a.company and b.company)
    if both_named and not hidden and compare_company(a.company, b.company) == DIFFERENT:
        return False
    if a.refs and b.refs:
        return bool(a.refs & b.refs)  # two different numbers are two jobs, whatever else agrees
    title = compare_role(a.role, b.role) if a.role and b.role else None
    if a.posted and b.posted and not a.posted & b.posted and title == SAME and compare_company(a.company, b.company) == SAME:
        return False
    if a.app and b.app:
        return a.app == b.app
    if title == DIFFERENT:
        return False
    if both_named and not hidden and title == SAME:
        return True
    if a.threads & b.threads:
        return True
    return (not hidden and not both_named and title == SAME and bool(a.sender) and a.sender == b.sender
            and not is_shared_mailer(domain_of(a.sender)))


def _same_attempt(mine: dict[str, Any], theirs: dict[str, Any]) -> bool:
    """A receipt held back by an open "did you apply again?" question, of the same day, is about that very attempt."""
    day = (theirs.get("draft") or {}).get("date_applied")
    return bool(theirs.get("again") and not mine.get("again") and mine.get("event") == "acknowledged" and day
                and (mine.get("draft") or {}).get("date_applied") == day
                and mine.get("similar_app_code") == theirs.get("similar_app_code"))


def _weight(type_: str, app_code: str | None, payload: dict[str, Any]) -> int:
    """Which of two items' questions the one item asks: the one that decides most."""
    if type_ == "blocked_status_change":
        return 4
    if type_ == "new_application":
        return 3 if payload.get("similar_app_code") else 1  # "is it this one?" outlives "it is not on your list"
    return 2 if app_code else 0


def _fuller(*names: str | None) -> str | None:
    """The longest name stated that names somebody: a short form says less."""
    stated = [n for n in names if n]
    real = [n for n in stated if not is_placeholder_company(norm_company(n))]
    return max(real or stated, key=len, default=None)


def _entry(message_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {"id": message_id, "date": payload.get("received_at"), "subject": payload.get("subject"),
            "thread_id": payload.get("thread_id")}


def _merged(idx: Index, item: dict[str, Any], message_id: str, type_: str, app_code: str | None,
            payload: dict[str, Any], reason: str) -> dict[str, Any]:
    """The columns of the one item after this e-mail joined it."""
    old = item.get("payload") or {}
    known = item_message_id(item)
    newest = message_id == known or str(payload.get("received_at")) >= str(old.get("received_at"))
    newer, older = (payload, old) if newest else (old, payload)
    ours, theirs = (type_, app_code, payload, reason), (item["type"], item.get("app_code"), old, item.get("reason"))
    asks, other = (ours, theirs) if _weight(*ours[:3]) > _weight(*theirs[:3]) else (theirs, ours)
    kind, code = asks[0], asks[1] or other[1]

    out = {**older, **{k: v for k, v in newer.items() if v is not None}}
    if not newer.get("deadline") and _kind(newer) not in (None, _kind(older)):
        out.pop("deadline", None)  # the older mail's date is for something else
    for key in _DECISION:
        out.pop(key, None)
        if key in asks[2]:
            out[key] = asks[2][key]
    if "answer" in (old.get("group"), payload.get("group")):
        out["group"] = "answer"
    else:
        out["group"] = asks[2].get("group")

    said = [p.get("draft") or p for p in (old, payload)]
    app = idx.apps.get(code or "") if kind != "new_application" else None
    company = app["company"] if app else _fuller(*(s.get("company") for s in said))
    role = app["role"] if app else _fuller(*(s.get("role") for s in said))
    if kind == "new_application":  # not on the list: an application it was attached to is at most a resemblance
        if code:
            out["similar_app_code"] = out.get("similar_app_code") or code
        code = None
        out["draft"] = {**out.get("draft", {}), "company": company, "role": role}
        if ref := out["draft"].get("job_ref") or next((s["job_ref"] for s in said if s.get("job_ref")), None):
            out["draft"]["job_ref"] = ref  # the mail that decides the question need not be the one that states it
    out.update(company=company, role=role)

    primary = message_id if newest else known
    entries = {r["id"]: r for r in old.get("related") or []}
    entries[known] = entries.get(known) or _entry(known, old)
    entries[message_id] = entries.get(message_id) or _entry(message_id, payload)
    entries.pop(primary, None)
    if entries:
        out["related"] = sorted(entries.values(), key=lambda r: str(r.get("date")), reverse=True)
    return {"type": kind, "app_code": code, "gmail_message_id": primary, "payload": out, "reason": asks[3]}


def open_question(store, idx: Index, payload: dict[str, Any]) -> str | None:
    """The application an open "is it APP-x?" question about this job points at. Until you answer it, the job is neither
    added nor taken off the list: later mail about it is asked too."""
    mine = _job(idx, None, payload)
    for item in store.open_review_items():
        if item["type"] == "unsure_email":  # nobody knows yet what it asks
            continue
        theirs = item.get("payload") or {}
        code = theirs.get("similar_app_code") or theirs.get("suggested_app_code")
        if code and _same_job(mine, _job(idx, item.get("app_code"), theirs)):
            return code
    return None


def place(store, idx: Index, message_id: str, type_: str, app_code: str | None, payload: dict[str, Any], reason: str) -> bool:
    """Put this item into the open one about the same job. False: there is none, so it is created as usual."""
    if not _foldable(type_, payload):
        return False
    mine = _job(idx, app_code, payload)
    found = []
    for item in store.open_review_items():
        theirs = item.get("payload") or {}
        if not item_message_id(item) or not _foldable(item["type"], theirs):
            continue
        if not (_needs_you(payload) or _needs_you(theirs) or _same_attempt(payload, theirs)):
            continue
        if (payload.get("group") == "unconfirmed") != (theirs.get("group") == "unconfirmed"):
            continue  # an unverified sender's mail never rides along with a verified one
        named = message_id in item_message_ids(item)
        if named or _same_job(mine, _job(idx, item.get("app_code"), theirs)):
            found.append((not named, not (app_code and item.get("app_code") == app_code), item["id"], item))
    for *_, item in sorted(found, key=lambda f: f[:3]):
        if store.update_review_item(item["id"], _merged(idx, item, message_id, type_, app_code, payload, reason)):
            return True
    return False
