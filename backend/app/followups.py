"""Follow-ups: nudges you sent in the ORIGINAL application's thread. Pure functions, no I/O.

A follow-up is a message YOU sent
- in the original application's thread: the thread of the first message you sent on one of the application's tracked
  threads (that message IS the application);
- after the application: on a later local day (app/zone.py) than the application e-mail (a second send
  minutes after it is a correction or a re-attached CV, not a nudge);
- before anyone else has written in that thread. The first incoming message in the thread, a reply or an automatic
  reply, closes the window: later sent mail is a conversation, not a follow-up. A delivery notice is not somebody
  writing: after a bounce or a delay you are still waiting.

Mail in other threads is never a follow-up, however it is addressed, and neither is a forward ("Fwd:" / "FW:"). They are counted in order (1st, 2nd, ...).

`mail_facts` reads the same stored mail for what the pages show: has anything come back, and did the mail arrive.

The count is DERIVED from the stored mail, never incremented, so a re-sync (or a scheduled task that already recorded
the same follow-up in Supabase) cannot double count: the write is `follow_up_count = max(stored, derived)` and
`last_follow_up_date = max(stored, latest follow-up)`. A derived value lower than the stored one is ignored.
"""
import re
from datetime import date, datetime
from functools import cache
from typing import Any, Callable

from . import zone
from .noise import is_bounce, is_delivery_notice

_FORWARD = re.compile(r"^\s*(fwd?|fw)\s*:", re.I)  # "Fwd:", "FW:": passing the mail on, not nudging the employer


def is_forward(subject: str | None) -> bool:
    return bool(_FORWARD.match(subject or ""))


def _dt(v: Any) -> datetime:
    return v if isinstance(v, datetime) else datetime.fromisoformat(str(v))


def sent_date(row: dict[str, Any]) -> date:
    return _dt(row["received_at"]).astimezone(zone.current()).date()


_Notice = Callable[[str | None], bool]  # is_delivery_notice, or the same answers remembered during one call


def _is_incoming(row: dict[str, Any], notice: _Notice = is_delivery_notice) -> bool:
    """Mail somebody sent you: not your own, and not a delivery notice."""
    return (row.get("direction") or "in") == "in" and not notice(row.get("from_address"))


def _undelivered(rows: list[dict[str, Any]], notice: _Notice) -> bool:
    """The last permanent delivery failure has had no successful contact after it: no mail came back, and nothing you
    sent afterwards, on whichever of the application's threads (being after the last failure, it did not bounce)."""
    bounced = [r for r in rows if (r.get("direction") or "in") == "in" and notice(r.get("from_address"))
               and is_bounce(r.get("from_address"), r.get("subject"))]
    if not bounced:
        return False
    last = max(bounced, key=lambda r: _dt(r["received_at"]))
    when = _dt(last["received_at"])

    def got_through(r: dict[str, Any]) -> bool:
        if _is_incoming(r, notice):
            return True
        return r.get("direction") == "out" and not _FORWARD.match(r.get("subject") or "")

    return not any(_dt(r["received_at"]) > when and got_through(r) for r in rows)


def mail_facts(apps: list[dict[str, Any]], rows: list[dict[str, Any]]) -> dict[str, dict[str, bool]]:
    """{app_code: {"has_incoming", "undelivered"}} from all stored mail, in one pass. An application's mail is what is
    linked to it and what sits on its threads, including the thread of a linked mail (a sent application found by its
    address has its bounce there)."""
    notice = cache(is_delivery_notice)  # taking a sender apart is most of the work; nothing is kept after this call
    by_thread: dict[str, list[dict[str, Any]]] = {}
    linked: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        if not r.get("received_at"):
            continue
        by_thread.setdefault(r["gmail_thread_id"], []).append(r)
        if r.get("app_code"):
            linked.setdefault(r["app_code"], []).append(r)
    out = {}
    for app in apps:
        own = linked.get(app["app_code"], [])
        threads = {*(app.get("gmail_thread_ids") or []), *(r["gmail_thread_id"] for r in own)}
        mine = list({r["gmail_message_id"]: r for r in [*own, *(r for t in threads for r in by_thread.get(t, []))]}.values())
        out[app["app_code"]] = {"has_incoming": any(_is_incoming(r, notice) for r in mine), "undelivered": _undelivered(mine, notice)}
    return out


def follow_ups(app: dict[str, Any], rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The follow-ups for `app`, oldest first (index 0 is the 1st follow-up). `rows` are stored/processed e-mails
    (both directions); only rows on the application's tracked threads matter."""
    tracked = set(app.get("gmail_thread_ids") or [])
    sent: dict[str, dict[str, Any]] = {}
    for r in rows:
        if r.get("direction") == "out" and r["gmail_thread_id"] in tracked and not _FORWARD.match(r.get("subject") or ""):
            sent.setdefault(r["gmail_message_id"], r)
    ordered = sorted(sent.values(), key=lambda r: _dt(r["received_at"]))
    if not ordered:
        return []
    application, thread = ordered[0], ordered[0]["gmail_thread_id"]
    incoming = [_dt(r["received_at"]) for r in rows if _is_incoming(r) and r["gmail_thread_id"] == thread]
    first_incoming = min(incoming) if incoming else None
    return [
        r
        for r in ordered[1:]
        if r["gmail_thread_id"] == thread
        and sent_date(r) > sent_date(application)
        and (first_incoming is None or first_incoming > _dt(r["received_at"]))
    ]


def follow_up_changes(app: dict[str, Any], found: list[dict[str, Any]]) -> dict[str, Any]:
    """Columns to write: only values that go UP. Empty when the stored values already cover what the mail shows."""
    changes: dict[str, Any] = {}
    if not found:
        return changes
    stored_n = int(app.get("follow_up_count") or 0)
    if len(found) > stored_n:
        changes["follow_up_count"] = len(found)
    latest = max(sent_date(r) for r in found)
    stored_d = app.get("last_follow_up_date")
    if stored_d is None or latest > date.fromisoformat(str(stored_d)[:10]):
        changes["last_follow_up_date"] = latest.isoformat()
    return changes
