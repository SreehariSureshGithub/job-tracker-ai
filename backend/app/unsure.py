"""Mail that nobody could read for sure, as a question: "We could not read this for sure".

For people who were invited, and for the owner while the server has no Gemini key (`asks`); with one, the owner's mail
waits for the AI as it always did. Such mail is stored as `pending` and has one open review item of type `unsure_email`, so
that nothing waits where its owner cannot see it. The item keeps what the
rules would have asked (a suggested application, a draft). It ends in one of three ways:
- the person says what the mail is (`answer`): applied to its application as if the rules had read it, or turned into the
  ordinary question about an application;
- the person dismisses it;
- a key is added and Gemini reads the mail in a later sync, which closes the item last.

Whoever settles a mail does so under `settling`, and looks first whether it is still open. So what a person answered is
neither sent to Gemini by a later step nor overwritten by an answer that was under way.
"""
from datetime import datetime
from typing import Any

from . import ai, emails_repo
from .classifier import STATUS_FOR_CLASS
from .config import Settings
from .intake import CLASS_EVENT, platform_of
from .review import UNSURE, UNSURE_GROUP, ReviewError, Store, app_or_fail, attach_changes, local_date, same_job, write_app
from .sync_gate import KeyedLocks

TYPE, GROUP = UNSURE, UNSURE_GROUP
REASON = "We could not read this for sure"
KINDS = {  # what the buttons say -> how such a mail is classified
    "received": "Auto-ack", "rejection": "Rejection", "interview": "Interview", "test": "Assessment",
    "reply": "Recruiter Reply", "not_job": "Irrelevant",
}
_WAITING = ("interview", "test", "reply")  # what a person has to do something about
_locks = KeyedLocks()


def asks(s: Settings, person) -> bool:
    """Does mail that could not be read become a question to this person?"""
    return not person.is_owner or not ai.key_for(s, person)


def settling(user_id: str | None):
    """Held while a mail of this person is settled, by them or by a sync."""
    return _locks.get(user_id)


# ---- the sync's side --------------------------------------------------------------------------------------------


def payload_of(asked: dict[str, Any]) -> dict[str, Any]:
    """The question the rules would have asked, put aside until it is known what the mail is."""
    kept = {k: v for k, v in asked.items() if k not in ("suggested_status", "current_status", "action_needed")}
    return {**kept, "group": GROUP, "unconfirmed": asked.get("group") == "unconfirmed"}


def _of_row(row: dict[str, Any]) -> dict[str, Any]:
    return {"group": GROUP, "unconfirmed": True, "subject": row.get("subject"), "from": row.get("from_address"),
            "received_at": row.get("received_at"), "thread_id": row.get("gmail_thread_id"),
            "classification": row.get("classification"), "summary": row.get("summary")}


def make_good(store, *, ask: bool = True) -> int:
    """Mail that waits without an open question gets one (`ask`), and a question about mail that was read is closed. Both
    are left behind by a run cut short, or by a time before there were such questions. Returns how many were asked."""
    waiting = {r["gmail_message_id"]: r for r in store.all_pending()}
    named: set[str] = set()
    for item in store.open_review_items():
        mid = emails_repo.item_message_id(item)
        if item["type"] == TYPE and mid not in waiting:
            store.close_read_item(item)
        named.update(emails_repo.item_message_ids(item))
    asked = 0
    for mid, row in waiting.items():
        if ask and mid not in named:
            asked += store.create_review_item(TYPE, app_code=row.get("app_code"), gmail_message_id=mid,
                                              payload=_of_row(row), reason=REASON)
    return asked


def close_read(store, message_id: str) -> None:
    """The mail was read after all: its question goes, last of all."""
    for item in store.open_review_items():
        if item["type"] == TYPE and emails_repo.item_message_id(item) == message_id:
            store.close_read_item(item)


# ---- the person's side -------------------------------------------------------------------------------------------


def _wrote_since(store: Store, email: dict[str, Any]) -> bool:
    at = email.get("received_at")
    return bool(at) and any(
        m.get("direction") == "out" and m.get("received_at")
        and datetime.fromisoformat(m["received_at"]) > datetime.fromisoformat(at)
        for m in store.thread_emails(email.get("gmail_thread_id")))


def _on_application(store: Store, item: dict[str, Any], email: dict[str, Any], kind: str) -> tuple[dict[str, Any], bool]:
    """(the application after the answer, whether the mail now waits for a reply). News from before the application's
    last update is history: it is linked and moves nothing, as when the rules read it."""
    app = app_or_fail(store, item["app_code"])
    received = local_date(email.get("received_at"))
    older = received is not None and received.isoformat() < str(app.get("last_update_date") or "")[:10]
    changes = attach_changes(app, email)
    if older:
        changes = {k: v for k, v in changes.items() if k == "gmail_thread_ids"}
    row = write_app(store, app, changes)
    return row, kind in _WAITING and not older and not _wrote_since(store, email)


def _ordinary(store: Store, item: dict[str, Any], email: dict[str, Any], kind: str) -> dict[str, Any]:
    """The question about an application that takes this one's place."""
    payload = {k: v for k, v in (item.get("payload") or {}).items() if k != "unconfirmed"}
    cls = KINDS[kind]
    payload.update(classification=cls, confidence=1.0, event=CLASS_EVENT[cls])
    unconfirmed = bool((item.get("payload") or {}).get("unconfirmed"))
    draft = payload.get("draft") or payload
    similar = (payload.get("similar_app_code") or payload.get("suggested_app_code")
               or same_job(store, draft.get("company"), draft.get("role"), draft.get("job_ref")))  # added since the mail came
    if kind == "received":
        received = local_date(email.get("received_at") or payload.get("received_at"))
        payload["draft"] = payload.get("draft") or {
            "company": payload.get("company"), "role": payload.get("role"),
            "platform": platform_of(email.get("from_address") or payload.get("from")),
            "date_applied": received.isoformat() if received else None, "subject": payload.get("subject"),
        }
        payload["group"] = "unconfirmed" if unconfirmed else "duplicate" if similar else "other"
        if similar:
            payload["similar_app_code"] = similar
        payload.pop("suggested_app_code", None)
        return {"type": "new_application", "payload": payload,
                "reason": f"It may be {similar}." if similar else "A job that is not on your list."}
    payload["group"] = "unconfirmed" if unconfirmed else "answer" if kind in _WAITING else "other"
    if similar:
        payload["suggested_app_code"] = similar
    if status := STATUS_FOR_CLASS[cls]:
        payload["suggested_status"] = status
    for key in ("draft", "similar_app_code"):
        payload.pop(key, None)
    return {"type": "unmatched_email", "payload": payload, "reason": "Which application is it about?"}


def answer(store: Store, item_id: int, kind: str) -> dict[str, Any]:
    """What the person says the mail is. Call it under `settling`. The application first, then the mail, the item last:
    cut short, the question is still there. Returns {"item_id", "status", "app_code", "application"}."""
    item = store.get_item(item_id)
    if item is None:
        raise ReviewError("Review item not found.", 404)
    if item["status"] != "open":
        raise ReviewError(f"This item was already {item['status']}.", 409)
    if (item.get("payload") or {}).get("answered_as"):
        raise ReviewError("You have already said what this mail is.", 409)
    if item["type"] != TYPE:
        raise ReviewError("This item asks something else.", 400)
    mid = emails_repo.item_message_id(item)
    email = {**((store.get_email(mid) if mid else None) or {}), "classification": KINDS[kind]}
    row, change = None, None
    read = {"classification": KINDS[kind], "confidence": 1.0, "summary_source": "rules"}
    if kind == "not_job":
        read["app_code"] = None  # whatever thread it came on
    elif item.get("app_code"):
        row, waits = _on_application(store, item, email, kind)
        if waits:
            payload = {**payload_without_question(item), "group": "answer", "classification": KINDS[kind],
                       "event": CLASS_EVENT[KINDS[kind]], "company": row["company"], "role": row["role"]}
            change = {"type": "unmatched_email", "payload": payload, "reason": "Waits for your answer."}
    else:
        change = _ordinary(store, item, email, kind)
    if mid:
        store.update_email(mid, read)
    if change:
        change["payload"]["answered_as"] = kind
    status = "open" if change else "dismissed" if kind == "not_job" else "approved"
    done = store.update_item(item_id, change) if change else store.close_item(item_id, status)
    if not done:
        raise ReviewError("This item was resolved elsewhere a moment ago.", 409)
    if mid and not change:
        store.clear_needs_review_if_done(mid)
    return {"item_id": item_id, "status": status, "app_code": row["app_code"] if row else None, "application": row}


def payload_without_question(item: dict[str, Any]) -> dict[str, Any]:
    asked = ("unconfirmed", "draft", "similar_app_code", "suggested_app_code", "candidates", "again")
    return {k: v for k, v in (item.get("payload") or {}).items() if k not in asked}
