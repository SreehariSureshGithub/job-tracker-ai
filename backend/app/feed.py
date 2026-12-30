"""Notifications (things that need you) and the activity feed (everything that happened). Read-only over existing
tables; the only write is the notification read state, kept in sync_state (no schema change).

Notifications, action-needed only:
- an interview invitation, an assessment, or a recruiter reply from a PERSON (last 30 days);
- every open review item;
- ONE grouped notification for all mail that could not be read for sure ("12 e-mails to look at");
- ONE grouped notification for all Direct Email follow-ups that are due ("12 follow-ups due").
Order: interview invites, recruiter replies, assessments, review items, then the follow-up group.
IDs are stable per thing ("email:<id>", "review:<id>"). The follow-up group ("followups") lists its members
("followup:<app>:<last contact>") and is read only when every member has been seen, so it comes back unread when a
new follow-up becomes due, never because one was dealt with.
"""
from datetime import date, datetime, timedelta, timezone  # noqa: F401 (timedelta used by the router)
from email.utils import parseaddr
from typing import Any

from . import zone
from .actions import follow_ups_due
from .emails_repo import item_message_id
from .logic import is_import_created
from .review import UNSURE
from .senders import sender_is_human
from .textclean import tidy

READ_KEY = "notifications_read"
KEEP_READ_DAYS = 120
RECENT_DAYS = 30
CLOSED = {"Rejected", "Withdrawn"}
_CLOSED = CLOSED
_ACTION_CLASSES = {"Interview": "Interview invite", "Assessment": "Assessment to complete", "Recruiter Reply": "Recruiter replied"}
_REVIEW_TITLES = {
    "new_application": "New application detected",
    "unmatched_email": "E-mail needs matching",
    "blocked_status_change": "Status change needs your OK",
    "conflict": "Conflicting change",
    UNSURE: "an e-mail we could not read",
}


def _sender(from_address: str | None) -> str:
    name, addr = parseaddr(from_address or "")
    return name or addr or "Someone"


# ---- notifications -------------------------------------------------------------------------------------------------


def _when(ts: Any) -> datetime:
    return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))


def closed_since(app: dict, status_log: list[dict], rejection_emails: list[dict]) -> datetime:
    """When this Rejected/Withdrawn application was closed, best evidence first:
    1. a Rejected application's newest rejection e-mail (when it arrived, not when a sync got round to it);
    2. the newest logged status change to its current status;
    3. the end of its last-update day (rows imported already closed have no log entry).
    """
    code, status = app["app_code"], app["status"]
    if status == "Rejected":
        got = [_when(e["received_at"]) for e in rejection_emails if e.get("app_code") == code and e.get("received_at")]
        if got:
            return max(got)
    logged = [_when(a["created_at"]) for a in status_log
              if a.get("app_code") == code and ((a.get("changes") or {}).get("status") or {}).get("to") == status]
    if logged:
        return max(logged)
    day = date.fromisoformat(str(app.get("last_update_date") or app["date_applied"])[:10])
    return datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=zone.current())


def build_notifications(
    *, emails: list[dict], review_items: list[dict], apps: dict[str, dict], app_rows: list[dict], today: date,
    follow_up_after_days: int, read: dict[str, str], closed_at: dict[str, datetime] | None = None,
    added: list[dict] | None = None,
) -> list[dict[str, Any]]:
    """`today` is the day follow-ups are due by (gmail_link.reminder_day).
    `closed_at`: for Rejected/Withdrawn applications, when they were closed (see closed_since).
    `added`: activity_log rows of applications the sync added by itself."""
    closed_at = closed_at or {}
    out: list[dict[str, Any]] = []
    # An e-mail waiting in Needs review is shown once, as its review item (which names the sender), not twice.
    under_review = {m for r in review_items if (m := item_message_id(r))}
    for e in emails:
        if e["gmail_message_id"] in under_review:
            continue
        cls = e.get("classification")
        if (e.get("direction") or "in") != "in" or cls not in _ACTION_CLASSES:
            continue
        if cls == "Recruiter Reply" and not sender_is_human(e.get("from_address"), e.get("subject")):
            continue  # automated mail is never "someone asking you for something"
        app = apps.get(e.get("app_code") or "")
        if app and app["status"] in _CLOSED:
            since = closed_at.get(app["app_code"])
            if since is None or not e.get("received_at") or _when(e["received_at"]) <= since:
                continue  # mail from before the application was closed no longer needs you
            # arrived AFTER it was closed: the recruiter may be offering something else, so it still notifies
        out.append({
            "id": f"email:{e['gmail_message_id']}",
            "kind": {"Interview": "interview", "Assessment": "assessment"}.get(cls, "reply"),
            "title": f"{_ACTION_CLASSES[cls]} · {app['company'] if app else _sender(e.get('from_address'))}",
            "detail": tidy(e.get("summary")) or tidy(e.get("subject")),
            "at": e.get("received_at"),
            "href": f"/applications/{app['app_code']}" if app else "/review",
            "app_code": app["app_code"] if app else None,
            "status": app["status"] if app else None,  # the CURRENT status, never what the e-mail once implied
        })
    if unread := [r for r in review_items if r["type"] == UNSURE]:
        n = len(unread)
        out.append({
            "id": "unsure",
            "member_ids": [f"review:{r['id']}" for r in unread],
            "kind": "review",
            "title": f"{n} e-mail{'s' if n != 1 else ''} we could not read for sure",
            "detail": "Say what each one is: it takes one click.",
            "at": max(r["created_at"] for r in unread),
            "href": "/review",
            "app_code": None,
            "status": None,
            "count": n,
        })
    for r in review_items:
        if r["type"] == UNSURE:
            continue
        app = apps.get(r.get("app_code") or "")
        p = r.get("payload") or {}
        out.append({
            "id": f"review:{r['id']}",
            "kind": "review",
            "title": ("Needs your answer" if app and r["type"] == "unmatched_email" else
                      _REVIEW_TITLES.get(r["type"], "Needs review")) + (
                f" · {app['company']}" if app else (f" · {_sender(p.get('from'))}" if p.get("from") else "")),
            "detail": tidy(p.get("subject")) or tidy(r.get("reason")),
            "at": r.get("created_at"),
            "href": f"/review#item-{r['id']}",
            "app_code": app["app_code"] if app else None,
            "status": app["status"] if app else None,
        })
    for row in added or []:
        app = apps.get(row.get("app_code") or "")
        if app:
            out.append({
                "id": f"added:{app['app_code']}",
                "kind": "review",  # something for you to look over; the bell has no kind of its own for this
                "title": f"New application added · {app['company']}",
                "detail": app.get("role"),
                "at": row.get("created_at"),
                "href": f"/applications/{app['app_code']}",
                "app_code": app["app_code"],
                "status": app["status"],
            })
    due = follow_ups_due(app_rows, today, follow_up_after_days)  # oldest first
    if due:
        newest = max(date.fromisoformat(f["due_on"]) for f in due)  # when the latest of them became due
        names = ", ".join(f["company"] for f in due[:3]) + (f" and {len(due) - 3} more" if len(due) > 3 else "")
        out.append({
            "id": "followups",
            "member_ids": [f"followup:{f['app_code']}:{f['last_contact']}" for f in due],
            "kind": "followup",
            "title": f"{len(due)} follow-up{'s' if len(due) != 1 else ''} due",
            "detail": f"Oldest: {due[0]['company']}, {due[0]['days_since']} days. {names}.",
            "at": datetime.combine(newest, datetime.min.time(), tzinfo=zone.current()).isoformat(),
            "href": "/applications?due=followup",
            "app_code": None,
            "status": None,
            "count": len(due),
        })
    for n in out:
        n["read"] = all(m in read for m in n["member_ids"]) if "member_ids" in n else n["id"] in read
    return sorted(out, key=lambda n: (_PRIORITY[n["kind"]], -_ts(n["at"])))


_PRIORITY = {"interview": 0, "reply": 1, "assessment": 2, "review": 3, "followup": 4}


def _ts(at: Any) -> float:
    return datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp() if at else 0.0


def prune_read(read: dict[str, str], now: datetime) -> dict[str, str]:
    cutoff = now - timedelta(days=KEEP_READ_DAYS)
    return {k: v for k, v in read.items() if datetime.fromisoformat(v) >= cutoff}


# ---- activity feed -------------------------------------------------------------------------------------------------

_HIDDEN = {"gmail_thread_ids", "updated_by", "updated_at", "created_at"}
_LABEL = {"follow_up_count": "follow-up count", "date_applied": "date applied", "last_update_date": "last update", "latest_reply_summary": "reply summary",
          "job_ref": "job link", "last_follow_up_date": "last follow-up", "status_locked": "status lock", "interview_at": "interview time"}
_REVIEW_DONE = {"approved": "Approved", "reassigned": "Re-attached", "dismissed": "Dismissed"}
_WHO = {"user": "You", "claude": "Claude", "app": "The app"}
# Consecutive events with the same actor and the same `group` key collapse into one row in the feed; `group_title`
# is that row's sentence with {n} for the count.


def _log_event(a: dict, apps: dict[str, dict]) -> dict | None:
    app = apps.get(a.get("app_code") or "") or {}
    base = {"id": f"log:{a['id']}", "at": a["created_at"], "actor": a["actor"], "app_code": a.get("app_code"),
            "company": app.get("company"), "role": app.get("role")}
    ch = a.get("changes") or {}
    who = _WHO.get(a["actor"], a["actor"])
    if a["action"] == "created":
        if is_import_created(a):
            return {**base, "kind": "created", "title": "Imported from tracker sheet", "detail": None,
                    "group": "imported", "group_title": "{n} applications imported from the tracker sheet"}
        return {**base, "kind": "created", "title": "Application added", "detail": None,
                "group": "created", "group_title": who + " added {n} applications"}
    if a["action"] != "updated":
        return None
    if "status" in ch:
        to = ch["status"].get("to")
        return {**base, "kind": "status", "title": f"Status: {ch['status'].get('from')} → {to}", "detail": None, "status": to,
                "group": f"status:{to}", "group_title": who + " moved {n} applications to " + str(to)}
    fu = ch.get("follow_up_count")
    if fu and (fu.get("to") or 0) > (fu.get("from") or 0):
        return {**base, "kind": "followup", "title": f"Follow-up #{fu['to']} recorded", "detail": None,
                "group": "followup_recorded", "group_title": who + " recorded follow-ups on {n} applications"}
    if fu:
        return {**base, "kind": "edit", "title": f"Follow-up count corrected ({fu.get('from')} → {fu.get('to')})", "detail": None,
                "group": "followup_corrected", "group_title": who + " corrected follow-up counts on {n} applications"}
    if "repair" in ch:  # scripts/repair_apply.py: {"to": "<item key>: <reason>"}
        reason = str(ch["repair"].get("to") or "").partition(": ")[2]
        return {**base, "kind": "edit", "title": f"Repair: {reason}", "detail": None,
                "group": f"repair:{reason}", "group_title": f"Repair: {reason} ({{n}} applications)"}
    fields = [f for f in ch if f not in _HIDDEN]
    if not fields:
        return None  # only bookkeeping (a thread linked): not worth a line in the feed
    what = ", ".join(_LABEL.get(f, f.replace("_", " ")) for f in fields)
    return {**base, "kind": "edit", "title": "Edited " + what, "detail": None,
            "group": "edit:" + ",".join(sorted(fields)), "group_title": who + " edited " + what + " on {n} applications"}


def build_activity(*, log: list[dict], emails: list[dict], reviews: list[dict], apps: dict[str, dict], limit: int) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for a in log:
        ev = _log_event(a, apps)
        if ev:
            events.append(ev)
    for e in emails:
        app = apps.get(e.get("app_code") or "") or {}
        out = e.get("direction") == "out"
        if not out and e.get("classification") in (None, "Irrelevant"):
            continue
        events.append({
            "id": f"email:{e['gmail_message_id']}", "at": e.get("received_at"), "actor": "user" if out else "email",
            "app_code": e.get("app_code"), "company": app.get("company"), "role": app.get("role"),
            "kind": "email_out" if out else "email_in",
            "title": f"You sent: {tidy(e.get('subject')) or '(no subject)'}" if out else f"{e.get('classification')} from {_sender(e.get('from_address'))}",
            "detail": tidy(e.get("summary")),
            "group": "email_out" if out else f"email_in:{e.get('classification')}",
            "group_title": "You sent {n} e-mails" if out else "{n} e-mails received: " + str(e.get("classification")),
        })
    for r in reviews:
        if (r.get("payload") or {}).get("read_later"):
            continue  # nobody answered it: the mail was read after all
        app = apps.get(r.get("app_code") or "") or {}
        events.append({
            "id": f"review:{r['id']}", "at": r.get("resolved_at"), "actor": "user", "app_code": r.get("app_code"),
            "company": app.get("company"), "role": app.get("role"), "kind": "review",
            "title": f"{_REVIEW_DONE.get(r['status'], r['status'].title())}: {_REVIEW_TITLES.get(r['type'], r['type']).lower()}",
            "detail": tidy((r.get("payload") or {}).get("subject")),
            "group": f"review:{r['status']}",
            "group_title": "You " + _REVIEW_DONE.get(r["status"], r["status"]).lower() + " {n} review items",
        })
    events = [e for e in events if e["at"]]
    events.sort(key=lambda e: datetime.fromisoformat(str(e["at"]).replace("Z", "+00:00")), reverse=True)
    return events[:limit]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
